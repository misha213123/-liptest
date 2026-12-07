"""Ranking Studio: use the existing Film Studio engine in an isolated child."""
from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import film_render as film
from film_rank_titles import one_word


def ranking_options(job):
    titles = job.get("rank_titles")
    if not isinstance(titles, list) or not 1 <= len(titles) <= 10:
        raise ValueError("Рейтинг: от 1 до 10 строк.")
    clean = []
    for title in titles:
        if not isinstance(title, str):
            raise ValueError("Некорректное название рейтинга.")
        # ASS control tags and control characters must never reach libass.
        clean.append(one_word(re.sub(r"[\\{}\x00-\x1f\x7f]", " ", title)))
    current = job.get("rank_reveal", len(clean))
    if type(current) is not int or not 1 <= current <= len(clean):
        raise ValueError("Некорректный номер рейтинга.")
    direction = job.get("rank_direction", "down")
    if direction not in ("down", "up", "all"):
        raise ValueError("Некорректный порядок рейтинга.")
    return clean, current, direction


def layout_job(job):
    ratio = job.get("ratio")
    if ratio not in ("4:3", "16:9", "5:4", "3:2", "21:9", "5:3", "2:1"):
        ratio = "4:3"
    return {**job, "ratio": ratio, "canvas_ratio": "9:16", "blur_background": True}


def write_overlay(path, width, height, titles, current, direction, timeline=None):
    from film_rank_batch import ass_time
    scale = width / 1080
    step = min(round(112 * scale), round(height * .47 / len(titles)))
    font = max(18, min(round(58 * scale), round(step * .70)))
    y0 = round(height * .455)
    x_num = round(width * .065)
    x_title = round(width * .18)
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {width}\nPlayResY: {height}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Rank,Times New Roman,{font},&H00FFFFFF,&H00FFFFFF,&H26000000,&H26000000,0,-1,0,0,100,100,0,0,3,{max(3,round(10*scale))},0,7,0,0,0,1\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    lines = []
    for index, title in enumerate(titles, 1):
        y = y0 + (index - 1) * step
        lines.append(r"Dialogue: 0,0:00:00.00,9:59:59.00,Rank,,0,0,0,,{\an7\pos(" + f"{x_num},{y}" + r")}"+f"{index}.")
        intervals = timeline or [(0, 35999, current)]
        for begin, end, rank in intervals:
            visible = direction == "all" or (index >= rank if direction == "down" else index <= rank)
            if title and visible:
                fs = min(font, max(round(23*scale), round(width*.66 / max(1, len(title)) * 1.65)))
                lines.append(f"Dialogue: 0,{ass_time(begin)},{ass_time(end)},Rank,,0,0,0,," +
                             r"{\an7\pos(" + f"{x_title},{y}" + r")\fs" + str(fs) + "}" + title)
    path.write_text(header + "\n".join(lines) + "\n", encoding="utf-8-sig")


def canvas_filter_factory(job, overlay_path):
    titles, current, direction = ranking_options(job)

    def graph(iw, ih, w, h, strength=35):
        fw, fh = film.fit_frame(iw, ih, w, round(h * .42))
        write_overlay(overlay_path, w, h, titles, current, direction, job.get('_rank_timeline'))
        if job.get("rank_blur", True):
            sigma = max(1, min(80, int(strength)))
            bw, bh = max(2, int(w / 8) * 2), max(2, int(h / 8) * 2)
            result = (
                f"split=2[rankbg][rankfg];[rankbg]scale={bw}:{bh}:force_original_aspect_ratio=increase:"
                f"force_divisible_by=2,crop={bw}:{bh},gblur=sigma={sigma/4:.2f},"
                f"scale={w}:{h}:flags=bicubic,setsar=1,eq=brightness=-0.16[rankbase];"
                f"[rankfg]scale={fw}:{fh}:flags=lanczos,setsar=1[ranksharp];"
                f"[rankbase][ranksharp]overlay=(W-w)/2:0"
            )
        else:
            result = f"scale={fw}:{fh}:flags=lanczos,setsar=1,pad={w}:{h}:(ow-iw)/2:0:color=0x171717"
        return result + "," + film._ass_filter(overlay_path) + ",format=yuv420p"
    return graph


def rank_render(job):
    ranking_options(job)
    job = layout_job(job)
    job_id = str(job["id"])
    if not re.fullmatch(r"[a-f0-9]{12}", job_id):
        raise ValueError("Некорректный ID рендера.")
    root = film.RENDER_DIR / job_id
    root.mkdir(parents=True, exist_ok=True)
    import film_exports
    publish = film_exports.publish_final
    def publish_rank(source, _folder, settings, start, end):
        return publish(source, film.OUT / "rank_exports", settings, start, end)
    segments = job.get("rank_segments")
    if segments is None:
        with patch.object(film, "blur_canvas_filter", canvas_filter_factory(job, root / "ranking.ass")), \
             patch.object(film_exports, "publish_final", publish_rank):
            return {**film.render(job), "rank_layout": True}
    if not isinstance(segments, list) or not 2 <= len(segments) <= 10:
        raise ValueError("Общий ролик: от 2 до 10 моментов.")
    validated = []
    for segment in segments:
        if not isinstance(segment, dict):
            raise ValueError("Некорректная сцена.")
        start, end = film.sec(segment.get("start")), film.sec(segment.get("end"))
        if not 0 <= start < end or not 1 <= end-start <= 300:
            raise ValueError("Длительность сцены: от 1 до 300 секунд.")
        sub = {**job, "start": start, "end": end, "rank_reveal": segment.get("rank_reveal")}
        ranking_options(sub)
        validated.append(sub)
    limit = job.get('rank_total_seconds')
    if limit is not None:
        if type(limit) is not int or not 1 <= limit <= 1200:
            raise ValueError('Некорректный лимит длительности ТОП.')
        if sum(s['end']-s['start'] for s in validated) > limit+.05:
            raise ValueError('Общая длительность превышает выбранный лимит ТОП.')
    if job.get('rank_batch') is True:
        from film_rank_batch import can_batch, render_batch
        if can_batch(job, validated):
            return render_batch(job, validated, root, canvas_filter_factory, publish_rank)
        film.progress('Защита склеек: выбранные фильтры требуют отдельной обработки сцен', 0)
    parts = []
    results = []
    base_progress = film.progress
    count = len(validated)
    for i, sub in enumerate(validated):
        sub["id"] = job_id + f"_rank{i+1}"
        sub.pop("rank_segments", None)
        part_dir = film.RENDER_DIR / sub["id"]
        part_dir.mkdir(parents=True, exist_ok=True)
        def report(message, percent, index=i):
            base_progress(f"Момент {index+1}/{count}: {message}", min(96, int((index+min(100,max(0,percent))/100)*96/count)))
        with patch.object(film, "blur_canvas_filter", canvas_filter_factory(sub, part_dir / "ranking.ass")), \
             patch.object(film, "progress", report), \
             patch.object(film_exports, "publish_final", lambda *_: "final.mp4"):
            result = film.render(sub)
        parts.append(part_dir / "final.mp4")
        results.append(result)
    # All clips use the same source, canvas, fps and delivery profile.
    # Stream-copy avoids a second lossy video encode.
    manifest = root / "rank_concat.txt"
    manifest.write_text("".join("file '../" + p.parent.name + "/final.mp4'\n" for p in parts), encoding="utf-8")
    dest = root / "final.mp4"
    base_progress("Объединяю моменты без перекодирования", 97)
    film.run([film.FFMPEG, "-hide_banner", "-y", "-nostdin", "-f", "concat", "-safe", "0",
              "-i", str(manifest), "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
              "-movflags", "+faststart", str(dest)])
    info = film.probe(dest)
    expected = sum(film.probe(p)["duration"] for p in parts)
    first = results[0]
    if ((info["width"], info["height"]) != (first["width"], first["height"])
            or abs(info["duration"]-expected) > max(1, count*.3)
            or (job.get("fps") in ("30", "60") and abs(info["fps"]-float(job["fps"])) > .5)):
        raise RuntimeError("Общий ролик не прошёл проверку размера кадра или длительности.")
    name = publish_rank(dest, None, job, validated[0]["start"], validated[-1]["end"])
    (root / "export_name.txt").write_text(name, encoding="utf-8")
    base_progress("Рейтинг готов", 100)
    return {**first, "id": job_id, "export_name": name, "size_bytes": dest.stat().st_size,
            "fps": info["fps"], "width": info["width"], "height": info["height"],
            "captions": sum(r.get("captions", 0) for r in results), "rank_segments": count, "rank_layout": True}


def main():
    job = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    target = Path(sys.argv[2])
    if len(sys.argv) > 3 and sys.argv[3] == "preview":
        import film_preview
        with tempfile.TemporaryDirectory(prefix="rank_", dir=target.parent) as tmp:
            with patch.object(film_preview, "blur_canvas_filter", canvas_filter_factory(job, Path(tmp)/"ranking.ass")):
                result = film_preview.render_preview(layout_job(job), target)
        print(json.dumps(result, ensure_ascii=False))
        return
    try:
        result = rank_render(job)
        target.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False), flush=True)
    except Exception as exc:
        target.write_text(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), encoding="utf-8")
        raise


if __name__ == "__main__":
    main()
