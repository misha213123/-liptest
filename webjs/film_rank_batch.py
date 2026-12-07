"""Lossless source assembly followed by one Film Studio render."""
from __future__ import annotations

import shutil
import tempfile
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

import film_render as film


def ass_time(seconds):
    cs = max(0, round(seconds * 100))
    return f"{cs//360000}:{cs//6000%60:02d}:{cs//100%60:02d}.{cs%100:02d}"


def batch_timeline(scenes, fps):
    rate = Fraction(fps).limit_denominator(1001)
    timeline = []
    frame = 0
    for scene in scenes:
        frames = max(1, round((scene["end"] - scene["start"]) * rate))
        begin = float(frame / rate)
        frame += frames
        timeline.append((begin, float(frame / rate), scene["rank_reveal"], frames))
    return rate, timeline


def build_assembly_command(source, output, scenes, rate, timeline, audio):
    command = [film.FFMPEG, "-hide_banner", "-y", "-nostdin"]
    graph, inputs = [], []
    for i, (scene, (begin, end, _rank, frames)) in enumerate(zip(scenes, timeline)):
        duration = end - begin
        command += ["-threads", "1", "-ss", str(scene["start"]), "-t",
                    f"{scene['end']-scene['start']:.9f}", "-i", str(source)]
        graph.append(f"[{i}:v:0]setpts=PTS-STARTPTS,fps={rate},"
                     f"tpad=stop_mode=clone:stop_duration=0.15,trim=end_frame={frames},"
                     f"setpts=PTS-STARTPTS[v{i}]")
        inputs.append(f"[v{i}]")
        if audio:
            graph.append(f"[{i}:a:0]asetpts=PTS-STARTPTS,aresample=48000,apad,"
                         f"atrim=duration={duration:.9f},asetpts=PTS-STARTPTS[a{i}]")
            inputs.append(f"[a{i}]")
    graph.append("".join(inputs) + f"concat=n={len(scenes)}:v=1:a={int(audio)}[v]" + ("[a]" if audio else ""))
    command += ["-filter_complex_threads", "2", "-filter_complex", ";".join(graph),
                "-map", "[v]", "-c:v", "ffv1", "-level", "3", "-g", str(max(1, round(rate))),
                "-slices", "4", "-threads:v", "4"]
    if audio:
        command += ["-map", "[a]", "-c:a", "pcm_s24le"]
    else:
        command += ["-an"]
    return command + [str(output)]


def merge_subtitles(source, scenes, timeline, original_subtitles):
    """Reuse the original scene cache; shift ASS events, not word recognition."""
    def subtitles(_source, _start, _end, out, w, h, *args, **kwargs):
        header, events = None, []
        for i, (scene, (begin, end, _, _)) in enumerate(zip(scenes, timeline)):
            folder = out / f"rank_caption_{i}"
            folder.mkdir(parents=True, exist_ok=True)
            ass, _count = original_subtitles(source, scene["start"], scene["end"],
                                             folder, w, h, *args, **kwargs)
            lines = ass.read_text(encoding="utf-8-sig").splitlines()
            if header is None:
                header = [line for line in lines if not line.startswith("Dialogue:")]
            for line in lines:
                if not line.startswith("Dialogue:"):
                    continue
                fields = line.split(",", 9)
                if len(fields) != 10:
                    raise ValueError("Некорректная строка ASS.")
                a = max(0, film.sec(fields[1]))
                b = min(end-begin, film.sec(fields[2]))
                if b <= a:
                    continue
                fields[1], fields[2] = ass_time(begin+a), ass_time(begin+b)
                events.append(",".join(fields))
            fonts = folder / "caption_fonts"
            if fonts.is_dir():
                shutil.copytree(fonts, out / "caption_fonts", dirs_exist_ok=True)
        target = out / "subtitles.ass"
        target.write_text("\n".join((header or []) + events) + "\n", encoding="utf-8")
        return target, len(events)
    return subtitles


def scene_tracking(source, scenes, timeline, tracker):
    """Keep the original sampling density and reset tracking at montage cuts."""
    def track(_source, _start, _duration, width, height, focus="auto"):
        combined, detected = [], False
        for scene, (begin, end, _, _) in zip(scenes, timeline):
            duration = scene["end"]-scene["start"]
            points = tracker(source, scene["start"], duration, width, height, focus)
            if points:
                detected = True
                points = [(max(0, min(duration, t)), x, y) for t,x,y in points]
                points = [(begin+(end-begin)*t/duration, x,y) for t,x,y in points]
                if points[0][0] > begin:
                    points.insert(0, (begin, *points[0][1:]))
                if points[-1][0] < end:
                    points.append((end, *points[-1][1:]))
            else:
                points = [(begin, width/2, height/2), (end, width/2, height/2)]
            combined.extend(points)
        return combined if detected else []
    return track


def can_batch(job, scenes):
    # Temporal filters must never interpolate between unrelated clips.
    if str(job.get('fps')) in ('30','60') and job.get('optical_flow') and job.get('render_speed')!='fast':
        return False
    if job.get('face_beauty') or job.get('adaptive_ultra_hdr') or job.get('vivid_enabled') or job.get('cinematic_enabled'):
        return False
    total = sum(scene["end"]-scene["start"] for scene in scenes)
    if job.get("ai_detail_restore") is True and float(job.get("ai_detail_strength", 100)) > 0 and total > 29:
        return False
    model, rife = film.video2x_options(film.video2x_only_settings(job))
    if model != "off" or rife > 1:
        return False
    return total <= 299


def render_batch(job, scenes, root, canvas_factory, publish_rank):
    source = film.authorized_input(job)
    info = film.probe(source)
    if any(scene["end"] > info["duration"]+.01 for scene in scenes):
        raise ValueError("Момент выходит за длительность исходника.")
    rate, timeline = batch_timeline(scenes, info["fps"])
    total = timeline[-1][1]
    if total > 300:
        raise ValueError("Общий проход поддерживает до 300 секунд.")
    audio_probe = film.run([film.FFPROBE, "-v", "error", "-select_streams", "a:0",
                            "-show_entries", "stream=index", "-of", "csv=p=0", str(source)], timeout=30)
    audio = bool(audio_probe.stdout.strip())
    if not audio and job.get("captions", True):
        raise ValueError("В исходнике нет звуковой дорожки для субтитров.")
    original_progress = film.progress
    original_subtitles = film._make_subtitles
    original_tracker = film._track_centres
    import film_exports
    with tempfile.TemporaryDirectory(prefix="rank_batch_", dir=root) as tmp:
        assembled = Path(tmp) / "assembled.mkv"
        film.ui_phase("assembly", "Сборка всех моментов без потери качества", "CPU")
        original_progress("Собираю нарезку перед общим рендером", 1)
        film.encode_with_progress(build_assembly_command(source, assembled, scenes, rate, timeline, audio),
                                  total, progress_start=1, progress_span=12, stage="Сборка исходных моментов")
        metadata = film.probe(assembled)
        if ((metadata["width"], metadata["height"]) != (info["width"], info["height"])
                or abs(metadata["duration"]-total) > .3 or abs(metadata["fps"]-float(rate)) > .1):
            raise RuntimeError("Общая нарезка не прошла проверку размера, FPS или длительности.")
        full = {**job, "start": 0, "end": min(total, metadata["duration"])}
        full.pop("rank_segments", None)
        full["_rank_timeline"] = [(a,b,rank) for a,b,rank,_ in timeline]

        high = 13
        def report(message, percent):
            nonlocal high
            high = max(high, min(100, 13+int(max(0,min(100,percent))*.87)))
            original_progress("Общий рендер: "+message, high)

        with patch.object(film, "authorized_input", lambda _: assembled), \
             patch.object(film, "blur_canvas_filter", canvas_factory(full, root/"ranking.ass")), \
             patch.object(film, "_make_subtitles", merge_subtitles(source, scenes, timeline, original_subtitles)), \
             patch.object(film, "_track_centres", scene_tracking(source, scenes, timeline, original_tracker)), \
             patch.object(film_exports, "publish_final", publish_rank), \
             patch.object(film, "progress", report):
            result = film.render(full)
        return {**result, "rank_layout": True, "rank_segments": len(scenes), "rank_batch": True}
