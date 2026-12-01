"""Face-aware local skin retouch and adaptive Smart Colors for Film Studio.

Unlike a global blur, Face Beauty detects faces and smooths only a feathered
skin mask, protecting the eye and mouth regions. No remote APIs are called.
Smart Colors uses local CLAHE luminance enhancement and adaptive HSV
saturation. Neither pass is a proprietary CapCut/Topaz model or a guarantee
of recovering missing detail. All transforms happen at source FPS BEFORE
motion interpolation, the high-resolution export and burned-in subtitles.
"""
from __future__ import annotations

import math
import os
import subprocess
from pathlib import Path

from film_runtime import face_detector, optional_profile_detector
from film_render_status import metrics as ui_metrics, attempt as ui_attempt
import time

FLAGS = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def _level(job: dict, name: str, default: float) -> float:
    try:
        amount = float(job.get(name, default))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Неверная настройка Face Beauty / Smart Colors: {name}") from exc
    if not math.isfinite(amount) or amount < 0 or amount > 100:
        raise ValueError(f"Настройка {name} должна быть от 0 до 100.")
    return amount / 100.0


def settings(job: dict) -> dict:
    beauty = job.get("face_beauty", False)
    smart = job.get("smart_colors", False)
    if not isinstance(beauty, bool) or not isinstance(smart, bool):
        raise ValueError("Переключатели Face Beauty / Smart Colors должны быть true или false.")
    return {
        "beauty": beauty,
        "smart": smart,
        "skin": _level(job, "beauty_skin", 40),
        "tone": _level(job, "beauty_tone", 30),
        "colors": _level(job, "smart_color_strength", 45),
        "clarity": _level(job, "smart_clarity", 20),
    }


def active(options: dict) -> bool:
    return bool(
        options["beauty"] and (options["skin"] or options["tone"])
        or options["smart"] and (options["colors"] or options["clarity"])
    )


def _cv():
    try:
        import cv2
        import numpy as np
    except ImportError as exc:
        raise RuntimeError(
            "Face Beauty / Smart Colors требует opencv-python и numpy. "
            "Установи зависимости в .venv: pip install opencv-python numpy."
        ) from exc
    return cv2, np


def preflight(options: dict, model_cache: Path) -> None:
    if not active(options):
        return
    cv2, _ = _cv()
    if options["beauty"]:
        # Use the existing OpenCV model/cache; fail BEFORE paid ASR requests.
        face_detector(cv2, model_cache)


def detect_faces(frame, cv2, detector, profile=None) -> list[tuple[int, int, int, int]]:
    if detector is None:
        return []
    h, w = frame.shape[:2]
    factor = min(1.0, 800.0 / max(w, h))
    small = cv2.resize(frame, None, fx=factor, fy=factor) if factor < 1.0 else frame
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    gray = cv2.equalizeHist(gray)
    min_face = max(20, int(min(small.shape[:2]) * .055))
    candidates = list(detector.detectMultiScale(
        gray, scaleFactor=1.10, minNeighbors=4,
        minSize=(min_face, min_face),
    ))
    if profile is not None:
        candidates.extend(list(profile.detectMultiScale(
            gray, scaleFactor=1.12, minNeighbors=4,
            minSize=(min_face, min_face),
        )))
    # The profile cascade is directional. Try the opposite orientation
    # when the first two detectors found no face, rather than silently skip.
    if profile is not None and not candidates:
        mirrored=cv2.flip(gray,1)
        for x,y,bw,bh in profile.detectMultiScale(
                mirrored,scaleFactor=1.12,minNeighbors=4,minSize=(min_face,min_face)):
            candidates.append((gray.shape[1]-x-bw,y,bw,bh))
    scale = 1.0 / factor
    boxes = []
    for x, y, bw, bh in candidates:
        x, y = int(x * scale), int(y * scale)
        bw, bh = int(bw * scale), int(bh * scale)
        # Keep the bounding box inside the decoded image.
        x, y = max(0, x), max(0, y)
        bw, bh = min(w - x, bw), min(h - y, bh)
        if bw >= 32 and bh >= 32 and all(
            _overlap_ratio((x, y, bw, bh), other) < .50 for other in boxes
        ):
            boxes.append((x, y, bw, bh))
    return boxes[:5]


def _overlap_ratio(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    y = max(0, min(ay + ah, by + bh) - max(ay, by))
    intersection = x * y
    return intersection / max(1, min(aw * ah, bw * bh))


def smart_colors(frame, cv2, np, color_strength: float, clarity: float):
    if not color_strength and not clarity:
        return frame
    result = frame
    if color_strength:
        lab = cv2.cvtColor(result, cv2.COLOR_BGR2LAB)
        light, channel_a, channel_b = cv2.split(lab)
        # Cap CLAHE per-tile gain for a filmic look, not extreme HDR halos.
        clahe = cv2.createCLAHE(
            clipLimit=1.2 + 1.8 * color_strength,
            tileGridSize=(8, 8),
        )
        local_light = clahe.apply(light)
        alpha = .12 + .42 * color_strength
        light = cv2.addWeighted(light, 1 - alpha, local_light, alpha, 0)
        result = cv2.cvtColor(cv2.merge((light, channel_a, channel_b)), cv2.COLOR_LAB2BGR)
        hsv = cv2.cvtColor(result, cv2.COLOR_BGR2HSV)
        sat = hsv[:, :, 1].astype(np.float32)
        # Adaptively boost dull colors, not already-saturated yellows/reds.
        multiplier = 1 + .50 * color_strength * (1 - (sat / 255.0) ** 2)
        hsv[:, :, 1] = np.clip(sat * multiplier, 0, 255).astype(np.uint8)
        result = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
    if clarity:
        # Gentle edge contrast, not a substitute for a neural deblur model.
        blurred = cv2.GaussianBlur(result, (0, 0), 1.25)
        result = cv2.addWeighted(result, 1 + .44 * clarity, blurred, -.44 * clarity, 0)
    return result


class BeautyBilateralBackend:
    """Use OpenCL's GPU-capable UMat path only if it is faster and close to CPU.

    The geometric face masks and Haar detection stay on CPU. OpenCV can
    internally fall back for unsupported UMat kernels; do not claim CUDA
    or that all processing takes place on the device.
    """
    def __init__(self, cv2, np, enabled=False):
        self.cv2, self.np = cv2, np
        self.device = ""
        self.choices = {}
        self.used = False
        if not enabled:
            return
        try:
            if not cv2.ocl.haveOpenCL():
                return
            cv2.ocl.setUseOpenCL(True)
            device = cv2.ocl.Device_getDefault()
            if cv2.ocl.useOpenCL() and device.type() & cv2.ocl.Device_TYPE_GPU:
                self.device = str(device.name())
                print("[beauty] OpenCL GPU device available: "+self.device,flush=True)
        except Exception as exc:
            print("[beauty] OpenCL unavailable; CPU: "+str(exc)[:160],flush=True)

    def _gpu(self, region, diameter, color, space):
        cv2=self.cv2
        return cv2.bilateralFilter(cv2.UMat(region),diameter,color,space).get()

    def __call__(self, region, diameter, color, space):
        cv2,np=self.cv2,self.np
        cpu=lambda: cv2.bilateralFilter(region,diameter,color,space)
        pixels=region.shape[0]*region.shape[1]
        if not self.device or pixels < 96*96:
            return cpu()
        key=(region.ndim, 0 if pixels<256*256 else 1)
        if key not in self.choices:
            self.choices[key]=False
            try:
                # Compile/warm the actual operation before timing. Include
                # upload/download so tiny face regions never slow down.
                gpu_result=self._gpu(region,diameter,color,space)
                reference=cpu()
                delta=np.abs(gpu_result.astype(np.int16)-reference.astype(np.int16))
                if float(delta.max())>2 or float(delta.mean())>.25:
                    return reference
                begin=time.perf_counter()
                for _ in range(3):
                    cpu()
                cpu_time=time.perf_counter()-begin
                begin=time.perf_counter()
                for _ in range(3):
                    self._gpu(region,diameter,color,space)
                gpu_time=time.perf_counter()-begin
                self.choices[key]=gpu_time < cpu_time*.90
                print(f"[beauty] Bilateral {region.shape}: CPU {cpu_time:.3f}s / OpenCL {gpu_time:.3f}s; "
                      f"selected {'OpenCL' if self.choices[key] else 'CPU'}",flush=True)
                if self.choices[key]:
                    if not self.used:
                        self.used=True
                        ui_attempt("CPU-маски + OpenCL UMat · "+self.device)
                    return gpu_result
                return reference
            except Exception as exc:
                print("[beauty] OpenCL benchmark failed; CPU: "+str(exc)[:180],flush=True)
                return cpu()
        if self.choices[key]:
            try:
                return self._gpu(region,diameter,color,space)
            except Exception as exc:
                self.choices[key]=False
                print("[beauty] OpenCL filter failed; CPU fallback: "+str(exc)[:180],flush=True)
                if not any(self.choices.values()):
                    ui_attempt("CPU · OpenCV (OpenCL недоступен)")
        return cpu()


def beauty_face(frame, box, cv2, np, skin_strength: float, tone_strength: float,
                bilateral=None, stats=None):
    """Retouch skin within a soft face ellipse, preserving lips/eyes/contours."""
    if not skin_strength and not tone_strength:
        return frame
    x, y, w, h = [int(n) for n in box]
    height, width = frame.shape[:2]
    x, y = max(0, x), max(0, y)
    w, h = min(width - x, w), min(height - y, h)
    if w < 32 or h < 32:
        return frame
    region = frame[y:y + h, x:x + w]
    if region.size == 0:
        return frame
    # Face-aware geometric region, feathered to avoid obvious beauty borders.
    ellipse = np.zeros((h, w), dtype=np.uint8)
    cv2.ellipse(
        ellipse, (w // 2, h // 2), (max(1, int(w * .45)), max(1, int(h * .48))),
        0, 0, 360, 255, -1,
    )
    # A profile face can have its mouth and eye near either side of the
    # rectangle. Do not rely on a front-facing central mouth rectangle.
    ellipse[int(.22*h):int(.49*h), :] = 0
    ellipse[int(.70*h):int(.91*h), :] = 0

    ycrcb = cv2.cvtColor(region, cv2.COLOR_BGR2YCrCb)
    cr, cb = ycrcb[:, :, 1], ycrcb[:, :, 2]
    # Soft chroma confidence accepts cooler / warmer cinematic lighting.
    # Keep a geometric face mask and reject very dark pixels (hair/shadows).
    cr=cr.astype(np.float32);cb=cb.astype(np.float32)
    light=ycrcb[:,:,0].astype(np.float32)
    skin=np.clip((cr-109)/12,0,1)*np.clip((204-cr)/17,0,1)*np.clip((cb-57)/16,0,1)*np.clip((164-cb)/16,0,1)
    skin*=np.clip((light-18)/20,0,1)
    # Protect dark structural features relative to the face's own lighting.
    # This still permits retouch on skin in a uniformly dark scene.
    median=float(np.median(light[ellipse>0]))
    skin*=np.clip((light-.52*median)/max(8.,.23*median),0,1)
    inner_skin = cv2.erode(skin, np.ones((3,3), np.uint8))
    mask = ellipse.astype(np.float32)/255.0 * inner_skin
    feather = max(1.0, min(w,h)*.022)
    mask = cv2.GaussianBlur(mask,(0,0),feather)*inner_skin
    mask[int(.26*h):int(.44*h), :] = 0
    mask[int(.74*h):int(.87*h), :] = 0

    # Protect the nose, nostrils, lips, eyelids and other structural edges
    # even when the detected face is turned or the box is slightly offset.
    # Measure edges on a lightly smoothed guide, not on individual pores.
    guide=cv2.GaussianBlur(ycrcb,(5,5),1.1).astype(np.float32)
    gx=cv2.Sobel(guide,cv2.CV_32F,1,0,ksize=3,scale=.125)
    gy=cv2.Sobel(guide,cv2.CV_32F,0,1,ksize=3,scale=.125)
    edge=np.max(np.sqrt(gx*gx+gy*gy),axis=2)
    edge=cv2.dilate(edge,np.ones((3,3),np.uint8))
    protection=1./(1.+(edge/(6.+5.*skin_strength))**4)
    mask *= protection
    if float(mask.max()) < .05:
        return frame

    original=region.astype(np.float32)
    revised=original.copy()
    bilateral=bilateral or cv2.bilateralFilter
    if skin_strength:
        # Keep the native face geometry. A moderate-range bilateral filter
        # removes small fluctuations without merging unrelated features.
        # Never use the previous heavily downscaled Gaussian face layer.
        smooth=bilateral(region,9,20+32*skin_strength,3+5*skin_strength)
        # Stronger frequency separation at high settings. Smooth fine skin
        # texture without smearing the large structural edges in the mask.
        if skin_strength>.35:
            extra=(skin_strength-.35)/.65
            sigma=max(1.1,min(5.,min(w,h)*.022))
            soft=cv2.GaussianBlur(smooth,(0,0),sigma)
            smooth=cv2.addWeighted(smooth,1-.70*extra,soft,.70*extra,0)
        # Bound local pixel changes even at 100%; large dark/light features
        # cannot disappear into the surrounding skin.
        delta=np.clip(smooth.astype(np.float32)-original,-20.,20.)
        revised += delta*(mask*skin_strength)[:,:,None]
    if tone_strength:
        lab=cv2.cvtColor(np.rint(np.clip(revised,0,255)).astype(np.uint8),cv2.COLOR_BGR2LAB)
        lum=lab[:,:,0]
        even=bilateral(lum,9,16+18*tone_strength,4+4*tone_strength)
        change=np.clip(even.astype(np.float32)-lum.astype(np.float32),-10.,10.)
        new_lum=np.rint(np.clip(lum.astype(np.float32)+change,0,255)).astype(np.uint8)
        updated=lab.copy()
        updated[:,:,0]=new_lum
        before_bgr=cv2.cvtColor(lab,cv2.COLOR_LAB2BGR).astype(np.float32)
        after_bgr=cv2.cvtColor(updated,cv2.COLOR_LAB2BGR).astype(np.float32)
        revised += np.clip(after_bgr-before_bgr,-12.,12.)*(mask*tone_strength*.6)[:,:,None]
    revised=np.rint(np.clip(revised,0,255)).astype(np.uint8)
    if stats is not None:
        changed=np.max(np.abs(revised.astype(np.float32)-original),axis=2)>=2
        pixels=int(np.count_nonzero(changed))
        if pixels:
            stats["regions"]+=1
            stats["pixels"]+=pixels
    frame[y:y+h, x:x+w] = revised
    return frame


class VideoProcessor:
    def __init__(self, options: dict, cache_dir: Path, cv2=None, np=None,
                 detector=None, profile=None, use_gpu=False):
        if cv2 is None or np is None:
            cv2, np = _cv()
        self.cv2, self.np = cv2, np
        self.options = options
        self.bilateral=BeautyBilateralBackend(cv2,np,use_gpu and options['beauty'])
        self.detector = detector
        self.profile = profile
        if options["beauty"] and self.detector is None:
            self.detector = face_detector(cv2, cache_dir)
            self.profile = optional_profile_detector(cv2, cache_dir)
        self.frame_index = 0
        self.boxes = []
        self.missed = 0
        self.faces_seen = 0
        self.frames_with_faces=0
        self.frames_retouched=0
        self.retouch_stats={"regions":0,"pixels":0}
        self.previous_small = None
        self.last_detection = -100

    def process(self, frame):
        cv2, np = self.cv2, self.np
        # Detect hard scene cuts: reset previous faces so skin patches do not
        # incorrectly move with a person into a new, unrelated scene.
        if self.options["beauty"]:
            small = cv2.resize(frame, (40, 24))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            if self.previous_small is not None:
                difference = float(cv2.absdiff(gray, self.previous_small).mean())
                if difference > 34:
                    self.boxes = []
                    self.missed = 100
                    self.last_detection = -100
            self.previous_small = gray
            # Repeated expensive detection on every frame without a face
            # wastes CPU. Reacquire within five frames or immediately on cuts.
            interval = 7 if self.boxes else 5
            if self.frame_index-self.last_detection >= interval:
                self.last_detection = self.frame_index
                found = detect_faces(frame, cv2, self.detector, self.profile)
                if found:
                    self.boxes = found
                    self.missed = 0
                else:
                    self.missed += 1
                    if self.missed >= 3:
                        self.boxes = []
            if self.boxes:
                self.faces_seen += len(self.boxes)
                self.frames_with_faces+=1
        result = smart_colors(
            frame, cv2, np,
            self.options["colors"] if self.options["smart"] else 0,
            self.options["clarity"] if self.options["smart"] else 0,
        )
        if self.options["beauty"]:
            prior=self.retouch_stats["regions"]
            for box in self.boxes:
                result = beauty_face(result, box, cv2, np,
                                     self.options["skin"], self.options["tone"],
                                     bilateral=self.bilateral,stats=self.retouch_stats)
            if self.retouch_stats["regions"]>prior:
                self.frames_retouched+=1
        self.frame_index += 1
        return result


def _read_frame(reader, size: int) -> bytes:
    chunks = []
    remaining = size
    while remaining:
        part = reader.read(remaining)
        if not part:
            break
        chunks.append(part)
        remaining -= len(part)
    return b"".join(chunks)


def process_clip(
    source: Path, out: Path, ffmpeg: str, start: float, duration: float,
    fps: float, width: int, height: int, options: dict, cache_dir: Path,
    report=None, use_gpu=False,
) -> tuple[Path, dict]:
    """Local frame pass -> high-quality video-only MP4; later mux source audio."""
    if not active(options):
        raise ValueError("Face Beauty / Smart Colors not enabled.")
    if not 0 <= start or not 0 < duration <= 300 or not 1 <= fps <= 120:
        raise ValueError("Неверный диапазон времени для ретуши видео.")
    if width < 2 or height < 2 or width * height > 3840 * 2160:
        raise ValueError("Неверный размер источника для Face Beauty.")
    cv2, np = _cv()
    processor = VideoProcessor(options, cache_dir, cv2=cv2, np=np, use_gpu=use_gpu)
    frame_bytes = width * height * 3
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)

    decoder = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
        "-ss", str(start), "-i", str(source), "-t", str(duration),
        "-map", "0:v:0", "-an", "-sn", "-dn",
        "-vf", f"fps={fps:.7f},format=bgr24",
        "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1",
    ]
    encoder = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
        "-f", "rawvideo", "-pixel_format", "bgr24",
        "-video_size", f"{width}x{height}", "-framerate", f"{fps:.7f}",
        "-i", "pipe:0", "-an", "-c:v", "libx264", "-preset", "ultrafast",
        "-crf", "0", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        str(out),
    ]
    print(
        f"[beauty] Local face/skin processing at {width}x{height} "
        f"{fps:.2f} FPS. No cloud API calls.",
        flush=True,
    )
    # Avoid a blocked stderr pipe: log FFmpeg errors directly to disk.
    log = out.with_suffix(".beauty.log")
    frames = 0
    decoder_proc, encoder_proc = None, None
    try:
        with log.open("wb") as trace:
            decoder_proc = subprocess.Popen(
                decoder, stdout=subprocess.PIPE, stderr=trace,
                creationflags=FLAGS,
            )
            encoder_proc = subprocess.Popen(
                encoder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=trace, creationflags=FLAGS,
            )
            total = max(1, int(math.ceil(duration * fps)))
            last_report = -1
            metric_started=time.monotonic()
            last_metric=metric_started
            while True:
                raw = _read_frame(decoder_proc.stdout, frame_bytes)
                if not raw:
                    break
                if len(raw) != frame_bytes:
                    raise RuntimeError("Декодер отдал неполный кадр при ретуши лица.")
                # Copy because np.frombuffer(bytes) is read-only.
                frame = np.frombuffer(raw, np.uint8).reshape(height, width, 3).copy()
                cleaned = processor.process(frame)
                encoder_proc.stdin.write(cleaned.tobytes())
                frames += 1
                now=time.monotonic()
                if now-last_metric>=1.0 or frames>=total:
                    elapsed=now-metric_started
                    ui_metrics(frames,total,elapsed,unit="frames",fps=frames/max(.001,elapsed))
                    last_metric=now
                fraction = int(100 * frames / total)
                if fraction // 10 > last_report // 10:
                    last_report = fraction
                    if report:
                        report(
                            f"Ретушь: {processor.frames_retouched}/{frames} кадров изменено · лица {processor.frames_with_faces}/{frames}",
                            58 + min(3, int(3 * frames / total)),
                        )
            decoder_proc.stdout.close()
            encoder_proc.stdin.close()
            decode_code = decoder_proc.wait(timeout=60)
            encode_code = encoder_proc.wait(timeout=180)
            if frames < 1 or decode_code != 0 or encode_code != 0:
                raise RuntimeError(
                    f"Ошибка обработки Face Beauty / Smart Colors "
                    f"(кадры={frames}, decoder={decode_code}, encoder={encode_code}). "
                    "Открой *.beauty.log рядом с файлом рендера."
                )
        if not out.is_file() or out.stat().st_size < 500:
            raise RuntimeError("Face Beauty не сформировал видео.")
        info = {"frames": frames, "faces_detected_frames": processor.faces_seen,
                "frames_with_faces":processor.frames_with_faces,
                "frames_retouched":processor.frames_retouched,
                "retouched_regions":processor.retouch_stats["regions"],
                "opencl_bilateral_used":processor.bilateral.used,
                "opencl_device":processor.bilateral.device if processor.bilateral.used else ""}
        print(
            f"[beauty] Completed {frames} frames; detected faces on "
            f"{processor.frames_with_faces} frames; visibly changed "
            f"{processor.frames_retouched} frames (>=2/255 pixel change).",
            flush=True,
        )
        return out, info
    finally:
        for proc in (decoder_proc, encoder_proc):
            if proc and proc.poll() is None:
                try:
                    proc.kill()
                    proc.wait(timeout=10)
                except (OSError, subprocess.TimeoutExpired):
                    pass


def process_preview_image(path: Path, job: dict, cache_dir: Path) -> dict:
    options = settings(job)
    if not active(options):
        return {"enabled": False, "faces": 0}
    cv2, np = _cv()
    image = cv2.imread(str(path))
    if image is None:
        raise RuntimeError("Не удалось прочитать миниатюру для Face Beauty.")
    processor = VideoProcessor(options, cache_dir, cv2=cv2, np=np)
    updated = processor.process(image)
    if not cv2.imwrite(str(path), updated, [int(cv2.IMWRITE_JPEG_QUALITY), 95]):
        raise RuntimeError("Не удалось сохранить миниатюру после ретуши.")
    return {"enabled": True, "faces": processor.faces_seen,
            "retouched_regions":processor.retouch_stats["regions"],
            "changed_pixels":processor.retouch_stats["pixels"]}
