"""Recover a completed-but-crashed Video2X job without AI reprocessing.

Only use existing local job files. Never overwrite the source or a final MP4.
"""
import argparse
import re
import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"webjs"))
from film_render import (RENDER_DIR,FFMPEG,FFPROBE,probe,encode_accelerated,
                         optical_motion_filter,blur_canvas_filter,_ass_filter)
from film_video2x import validate_completed_video

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("job")
    parser.add_argument("--foreground",nargs=2,type=int,required=True)
    parser.add_argument("--canvas",nargs=2,type=int,required=True)
    parser.add_argument("--fps",type=int,choices=(30,60),default=60)
    parser.add_argument("--blur",type=int,choices=range(1,81),default=35)
    parser.add_argument("--model",choices=("realesrgan-plus","realesr-animevideov3"),default="realesrgan-plus")
    args=parser.parse_args()
    if not re.fullmatch(r"[a-f0-9]{12}",args.job):
        parser.error("Invalid local job ID")
    for value in args.foreground+args.canvas:
        if value<2 or value>8192 or value%2:
            parser.error("Dimensions must be even and within 2..8192")
    out=RENDER_DIR/args.job
    prepared=out/"film_prepared.mp4"
    enhanced=out/"video2x_upscaled.mp4"
    dest=out/"final.mp4"
    temp=out/"recovery_foreground.mp4"
    candidate=out/"recovery_final.mp4"
    if dest.exists() or temp.exists() or candidate.exists():
        raise RuntimeError("Output already exists; no files overwritten.")
    verified=validate_completed_video(FFPROBE,prepared,enhanced,args.model)
    print(f"[recovery] Verified {verified['frames']}/{verified['expected_frames']} AI frames.",flush=True)
    duration=probe(prepared)["duration"]
    if duration<=0 or duration>301:
        raise RuntimeError("Invalid source duration")
    fw,fh=args.foreground
    cw,ch=args.canvas
    filters=[f"scale={fw}:{fh}:flags=lanczos","setsar=1"]
    motion=optical_motion_filter(verified["fps"],args.fps,True,True)
    filters.append(motion or f"fps={args.fps}")
    filters.extend(["tpad=stop_mode=clone:stop_duration=0.25","format=yuv420p"])
    encode_accelerated([FFMPEG,"-hide_banner","-n","-nostdin","-i",str(enhanced),
        "-i",str(prepared),"-map","0:v:0","-map","1:a:0?","-t",str(duration),
        "-vf",",".join(filters),"-c:v","libx264","-preset","fast","-crf","15",
        "-c:a","aac","-b:a","256k","-movflags","+faststart",str(temp)],
        duration,turbo=True,progress_start=0,progress_span=85)
    graph=blur_canvas_filter(fw,fh,cw,ch,args.blur) if (fw,fh)!=(cw,ch) else "setsar=1"
    ass=out/"subtitles.ass"
    if ass.is_file():
        graph+=","+_ass_filter(ass)
    encode_accelerated([FFMPEG,"-hide_banner","-n","-nostdin","-i",str(temp),
        "-vf",graph,"-c:v","libx264","-preset","medium","-crf","15",
        "-c:a","copy","-movflags","+faststart",str(candidate)],duration,
        turbo=True,progress_start=85,progress_span=14)
    info=probe(candidate)
    if (info["width"],info["height"])!=(cw,ch) or abs(info["fps"]-args.fps)>.4 or abs(info["duration"]-duration)>.3:
        raise RuntimeError("Final verification failed; original files preserved.")
    if dest.exists():
        raise RuntimeError("Final output already exists; no files overwritten.")
    candidate.rename(dest)
    temp.unlink(missing_ok=True)
    print("[recovery] Ready: "+str(dest),flush=True)

if __name__=="__main__":
    main()
