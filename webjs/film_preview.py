"""Create an actual preview frame from an imported Film Studio video.

This is a local 1-frame FFmpeg preview, NOT an AI/Video2X enhancement.
The browser draws a sample caption on top for instant template previews.
"""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from film_render import (
    INPUT_DIR, FFMPEG, ROOT, _track_centres, probe, run, sec,
    blur_canvas_dimensions, blur_canvas_filter, source_borders, foreground_geometry,
)
from core.streamer_export import ASPECT_PRESETS
from film_filters import color_filters, clean_hd_filters, adapt_grade
from film_pro_color import pro_filters
from film_vivid import (vivid_filters, vivid_cleanup_filters, cinematic_job,
                        adaptive_job, exposure_samples, select_exposure_frame)
from film_aniflow import scaling_filter, preflight as aniflow_preflight
from film_beauty import process_preview_image, settings as beauty_settings, active as beauty_active
from film_ai_detail import restore_preview_frame, ai_source_dimensions


def render_preview(job: dict, output: Path) -> dict:
    from film_video2x import only_settings
    job = only_settings(job)
    input_id = str(job.get("input_id") or "")
    if not re.fullmatch(r"[a-f0-9]{24}\.(mp4|mkv|mov|webm|m4v)", input_id):
        raise ValueError("Предпросмотр доступен для импортированного файла.")
    source = INPUT_DIR / input_id
    if not source.is_file():
        raise ValueError("Исходный файл не найден. Импортируй видео заново.")
    dims = probe(source)
    ratio = str(job.get("ratio") or "9:16")
    if ratio not in ASPECT_PRESETS:
        raise ValueError("Неизвестный формат.")
    bx, by = ASPECT_PRESETS[ratio]
    iw, ih = dims["width"], dims["height"]
    start = sec(job.get("start", 0))
    end = sec(job.get("end", start + 5))
    if start < 0 or end <= start:
        raise ValueError("Укажи правильный диапазон времени.")
    if dims["duration"] and start >= dims["duration"]:
        raise ValueError(f"Начало сцены {start:.2f} с выходит за длительность исходника {dims['duration']:.2f} с. Проверь таймкоды.")
    try:
        position = float(job.get("preview_position", 50))
    except (TypeError, ValueError) as exc:
        raise ValueError("Позиция кадра должна быть от 0 до 100%.") from exc
    if not 0 <= position <= 100:
        raise ValueError("Позиция кадра должна быть от 0 до 100%.")
    # Use the middle of the selected scene rather than its opening seconds:
    # those often contain a black cut or transition.
    frame_time = start + (end - start) * position / 100.0
    if dims["duration"]:
        frame_time = min(frame_time, max(0, dims["duration"] - 0.12))
    frame_time = max(0, frame_time)
    blur_enabled = job.get("blur_background") is True
    canvas_ratio = str(job.get("canvas_ratio") or ratio)
    top, bottom = source_borders(job, source, start, min(end, dims["duration"] or end), iw, ih)
    samples = None
    scene = job.get("preview_scene")
    if scene in ("dark", "light"):
        samples = exposure_samples(source, start, end, top, bottom)
        frame_time = min(end, start + select_exposure_frame(samples, scene))
        if dims["duration"]:
            frame_time = min(frame_time, max(0, dims["duration"] - .12))
    job = cinematic_job(adapt_grade(job, source, start, end, top, bottom), source, start, end, top, bottom)
    job = adaptive_job(job, source, start, end, top, bottom, frame_time=frame_time, samples=samples)
    active_h = ih-top-bottom
    crop_w, crop_h, bx, by = foreground_geometry(
        iw, ih, top, bottom, bx, by, blur_enabled and canvas_ratio == ratio)
    center_x, center_y = iw / 2, top + active_h / 2
    detected = False
    if bool(job.get("face_tracking", True)):
        track_start = max(0, frame_time - 0.65)
        points = _track_centres(
            source, track_start, max(.05, frame_time - track_start),
            iw, ih, str(job.get("face_focus") or "auto"),
        )
        if points:
            detected = True
            # Last sampled point corresponds to the requested preview moment,
            # not the beginning of the tracking window.
            center_x = points[-1][1]
            center_y = points[-1][2]
        # This does not claim a face if Haar returned only fallback positions.
        # The full render logs the actual number of faces detected.
    x = min(iw - crop_w, max(0, round(center_x - crop_w / 2)))
    y = min(ih-bottom-crop_h, max(top, round(center_y - crop_h / 2)))
    # Keep the preview at native crop detail (up to 1080 px wide); the browser
    # scales it for display, but never receives the old 360 px thumbnail.
    if job.get("preview_quality") == "hd":
        # Preview at the chosen composition's HD dimensions (max 1920 on
        # the long edge), without promising additional recovered detail.
        factor = min(1.0, 1920 / max(bx, by))
        w, h = max(2, round(bx*factor/2)*2), max(2, round(by*factor/2)*2)
    else:
        w = min(1080, max(2, crop_w - crop_w % 2))
        h = max(2, int(round(w * by / bx / 2) * 2))
    detail_strength = float(job.get("ai_detail_strength", 100))
    neural_preview = job.get("ai_detail_preview", False) is True and detail_strength > 0
    delivery_w, delivery_h = w, h
    if neural_preview:
        w, h = ai_source_dimensions(crop_w, crop_h)
    base_filters = [f"crop={crop_w}:{crop_h}:{x}:{y}", f"scale={delivery_w}:{delivery_h}:flags=lanczos"]
    scale_graph = scaling_filter(job,w,h)
    if scale_graph.startswith("libplacebo="):
        if neural_preview:
            raise ValueError("Выбери Aniflow или нейросетевой предпросмотр.")
        aniflow_preflight(FFMPEG,scale_graph)
    if job.get("clean_hd") is True:
        clean_pre, clean_post = clean_hd_filters(job)
        enhanced_filters = [base_filters[0], *clean_pre, scale_graph, *clean_post]
    else:
        enhanced_filters = [base_filters[0], scale_graph, *color_filters(job, preview=True)]
    enhanced_filters[1:1]=vivid_cleanup_filters(job, preview=True)
    enhanced_filters.extend(pro_filters(job))
    enhanced_filters.extend(vivid_filters(job))
    post_ai_filters = []
    if neural_preview:
        # Clean and resize the native crop before inference; grade and sharpen
        # at delivery size after inference to avoid magnifying sharpness halos.
        split = enhanced_filters.index(scale_graph) + 1
        post_ai_filters = enhanced_filters[split:]
        enhanced_filters = enhanced_filters[:split]
    output.parent.mkdir(parents=True, exist_ok=True)
    before = output.with_name(output.stem + "_before.jpg")
    beauty = {"enabled": False, "faces": 0}
    native = output.with_name(output.stem+"_beauty_native.png")
    try:
        # Retouch the source frame before cropping and grading, just like
        # the video render. Original comparison remains untouched.
        if beauty_active(beauty_settings(job)):
            run([FFMPEG,"-hide_banner","-loglevel","error","-y","-nostdin",
                 "-ss",str(frame_time),"-i",str(source),"-frames:v","1",
                 "-threads:v","1",str(native)],timeout=45)
            beauty = process_preview_image(native,job,ROOT/"output"/"film_models")
        for filename,filters in ((before,base_filters),(output,enhanced_filters)):
            input_args = ["-i",str(native)] if filename==output and native.is_file() else ["-ss",str(frame_time),"-i",str(source)]
            run([FFMPEG,"-hide_banner","-loglevel","error","-y","-nostdin",
                 *input_args,"-frames:v","1","-vf",",".join(filters),"-q:v","1",str(filename)],timeout=75)
            if not filename.exists() or filename.stat().st_size<500:
                raise RuntimeError("FFmpeg не смог сформировать миниатюру.")
    finally:
        native.unlink(missing_ok=True)
    if neural_preview:
        # Show the AI result at the actual 1080p export dimensions instead
        # of throwing away restored detail by shrinking to the source size.
        w, h = delivery_w, delivery_h
        restore_preview_frame(
            output, FFMPEG, w, h,
            model=str(job.get("ai_detail_model") or "realesrgan-x4plus"),
            tile=int(job.get("ai_detail_tile", 64)),
            strength=float(job.get("ai_detail_strength", 100)),
            speed=str(job.get("ai_detail_speed") or "balanced"),
        )
        if post_ai_filters:
            graded = output.with_name(output.stem + "_graded.jpg")
            try:
                run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
                     "-i", str(output), "-vf", ",".join(post_ai_filters),
                     "-frames:v", "1", "-q:v", "1", str(graded)], timeout=75)
                graded.replace(output)
            finally:
                graded.unlink(missing_ok=True)
    if blur_enabled:
        canvas_w, canvas_h = blur_canvas_dimensions(canvas_ratio, 1080)
        for filename in (before, output):
            info = probe(filename)
            if (info["width"], info["height"]) != (canvas_w, canvas_h):
                tmp = filename.with_name(filename.stem + "_canvas.jpg")
                graph = blur_canvas_filter(info["width"], info["height"], canvas_w, canvas_h,
                                           job.get("blur_strength", 35))
                run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-nostdin",
                     "-i", str(filename), "-vf", graph, "-frames:v", "1",
                     "-q:v", "1", str(tmp)], timeout=75)
                tmp.replace(filename)
        w, h = canvas_w, canvas_h
    return {"ok": True, "width": w, "height": h,
            "beauty": beauty, "ai_preview": neural_preview,
            "grade_adaptation": job.get("grade_adaptation", ""),
            "ai_detail_strength": detail_strength,
            "at": round(frame_time, 3), "face_detected": detected,
            "source_width": iw, "source_height": ih,
            "crop_width": crop_w, "crop_height": crop_h, "letterbox_top": top, "letterbox_bottom": bottom}


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Usage: film_preview.py job.json output.jpg")
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    result = render_preview(payload, Path(sys.argv[2]))
    print(json.dumps(result, ensure_ascii=False))
