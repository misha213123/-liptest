"""Vivid SDR color grading, shared by Video2X export and still preview.

The skin-color lift is a soft hue/saturation mask, not a person detector.
A locally generated 3D LUT keeps the work inexpensive and flicker-free.
"""
from __future__ import annotations
import colorsys
import hashlib
import json
import math
from pathlib import Path
from film_luts import atomic_write, filter_path

CACHE=Path(__file__).resolve().parents[1]/"output"/"film_vivid"
SPECS=json.loads(r'''{"brightness":[-20,25,4.5],"contrast":[50,180,120],"saturation":[50,200,130],"gamma":[60,160,109],"skin":[0,40,12],"shadows":[0,40,15],"highlights":[0,40,20],"temperature":[-100,100,0],"tint":[-100,100,0],"clarity":[0,100,15],"sharpness":[0,100,25],"denoise":[0,100,25],"chroma_noise":[0,100,35],"deblock":[0,100,15],"detail_protect":[0,100,65]}''')


def validate(values):
    if not isinstance(values,dict):
        raise ValueError("Некорректные настройки Vivid.")
    result={}
    for key,(lo,hi,default) in SPECS.items():
        value=values.get(key,default)
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
            raise ValueError("Некорректный параметр Vivid: "+key)
        result[key]=round(max(lo,min(hi,value)),2)
    return result


def clip(v):
    return min(1.,max(0.,v))


def smooth(v):
    v=clip(v)
    return v*v*(3-2*v)


def skin_weight(rgb):
    hue,sat,_=colorsys.rgb_to_hsv(*rgb)
    distance=abs((hue-0.075+0.5)%1-0.5)
    return (1-smooth(distance/.105))*smooth((sat-.07)/.18)*(1-smooth((sat-.70)/.27))


CINEMA_DEFAULTS={"hdr":80,"exposure":75,"clarity":80,"sharpness":85,"warmth":65,"cool":70}

def cinematic_values(job):
    raw=job.get("cinematic_values") or {}
    if not isinstance(raw,dict):
        raise ValueError("Некорректные настройки Cinematic Look.")
    result={}
    for key,default in CINEMA_DEFAULTS.items():
        value=raw.get(key,default)
        if isinstance(value,bool) or not isinstance(value,(int,float)) or not math.isfinite(value):
            raise ValueError("Некорректный параметр Cinematic Look: "+key)
        result[key]=max(0,min(100,float(value)))
    return result


def cinematic_job(job,source,start,end,top=0,bottom=0):
    """Fixed grade per scene: sample exposure once, avoid per-frame flicker."""
    if job.get("cinematic_enabled") is not True:
        return job
    c=cinematic_values(job)
    darkness=0.0
    try:
        import cv2
        import numpy as np
        cap=cv2.VideoCapture(str(source))
        medians=[]
        try:
            for fraction in (.15,.35,.5,.65,.85):
                cap.set(cv2.CAP_PROP_POS_MSEC,(start+(end-start)*fraction)*1000)
                ok,frame=cap.read()
                if not ok or frame is None:
                    continue
                h,w=frame.shape[:2]
                active=frame[max(0,top):h-max(0,bottom),w//8:w-w//8]
                if not active.size:
                    continue
                gray=cv2.cvtColor(cv2.resize(active,(160,90)),cv2.COLOR_BGR2GRAY)
                if float(np.percentile(gray,90))>24:
                    medians.append((float(np.percentile(gray,50)),float(np.percentile(gray,90))))
        finally:
            cap.release()
        if medians:
            middle,bright=np.median(medians,axis=0)
            darkness=clip((95-float(middle))/75)*clip((210-float(bright))/100)
    except Exception as exc:
        print("[cinematic] Exposure sampling unavailable: "+str(exc)[:180],flush=True)
    # Manual Vivid sliders remain the baseline. Automatic exposure is a
    # small, dark-scene-only correction, never a replacement of user values.
    values=validate(job.get("vivid_values",{}))
    lift=c["exposure"]/100*darkness
    values["gamma"]=min(160,values["gamma"]+round(22*lift))
    values["brightness"]=min(25,values["brightness"]+round(3*lift,1))
    return {**job,"vivid_values":values,
            "cinematic_values":c,
            "grade_adaptation":f"Cinema: автоэкспозиция +{round(22*lift)} к гамме; ручные параметры сохранены"}


def grade_rgb(rgb,g):
    # Luma-based tone curve with fixed endpoints, rather than a hard
    # brightness offset; this keeps highlight and black headroom.
    l=sum(x*w for x,w in zip(rgb,(.2126,.7152,.0722)))
    x=clip(l)**(100/g["gamma"])
    y=clip(x+4*g["brightness"]/100*x*(1-x)
           +2*(g["contrast"]/100-1)*x*(1-x)*(2*x-1)
           +4*g["shadows"]/100*x*(1-x)**3
           -4*g["highlights"]/100*x**3*(1-x))
    if "cinema_hdr" in g:
        # A restrained S curve preserves deep black, with a bright mid/high
        # shoulder rather than a global wash of the shadows.
        strength=g["cinema_hdr"]/100
        y=clip(y+strength*.65*y*(1-y)*(2*y-1))
    # Lift warm midtone colors gently; avoid strong highlights and gray.
    y=clip(y+(g["skin"]/100)*.36*skin_weight(rgb)*4*y*(1-y)**2)
    if y>=l:
        a=(y-l)/max(1e-8,1-l)
        adjusted=[v+(1-v)*a for v in rgb]
    else:
        adjusted=[v*y/max(1e-8,l) for v in rgb]
    warmth=g["temperature"]/100*.075
    tint=g["tint"]/100*.055
    offsets=(warmth+tint/2,-tint,-warmth+tint/2)
    adjusted=[clip(v+off*4*v*(1-v)) for v,off in zip(adjusted,offsets)]
    if "cinema_warmth" in g:
        # Split toning with a soft skin mask: cool low luminance, warm skin
        # and bright midtones without tinting absolute black or white.
        skin=skin_weight(rgb)
        shadow=(1-smooth((l-.10)/.38))*(1-.92*skin)
        mid=smooth((l-.12)/.28)*(1-smooth((l-.76)/.24))
        warm=g["cinema_warmth"]/100*.075*mid*(.28+.72*skin)
        cool=g["cinema_cool"]/100*.065*shadow
        offsets=(warm-cool,.25*warm+.37*cool,-.65*warm+.8*cool)
        adjusted=[clip(v+off*4*v*(1-v)) for v,off in zip(adjusted,offsets)]
    hue,sat,value=colorsys.rgb_to_hsv(*adjusted)
    return colorsys.hsv_to_rgb(hue,clip(sat*g["saturation"]/100),value)


def cube(g,size=33):
    rows=["# Auto-Clipper Vivid SDR","LUT_3D_SIZE "+str(size),
          "DOMAIN_MIN 0 0 0","DOMAIN_MAX 1 1 1"]
    for b in range(size):
        for green in range(size):
            for r in range(size):
                rgb=grade_rgb((r/(size-1),green/(size-1),b/(size-1)),g)
                rows.append(" ".join(f"{clip(v):.7f}" for v in rgb))
    return ("\n".join(rows)+"\n").encode()


def vivid_cleanup_filters(job, preview=False):
    """Clean native crop before interpolation/upscale and before sharpening.
    Protection scales the spatial strengths, not a learned detail mask.
    Single-frame previews show spatial effects only.
    """
    if job.get("vivid_enabled") is not True:
        return []
    g=validate(job.get("vivid_values",{}))
    result=[]
    protect=1-.65*g["detail_protect"]/100
    if g["deblock"]:
        level=g["deblock"]/100*protect
        # A weak block-edge filter with restrained detection thresholds.
        result.append(f"deblock=filter=weak:block=8:alpha={.02+.14*level:.5f}:"
                      f"beta={.01+.075*level:.5f}:gamma={.01+.075*level:.5f}:delta={.01+.075*level:.5f}")
    if g["denoise"] or g["chroma_noise"]:
        # Explicit tiny nonzero strengths prevent hqdn3d deriving defaults
        # when only one channel is being cleaned.
        ls=max(.001,5*g["denoise"]/100*protect)
        cs=max(.001,6*g["chroma_noise"]/100)
        lt=.001 if preview else max(.001,5*g["denoise"]/100)
        ct=.001 if preview else max(.001,6*g["chroma_noise"]/100)
        result.append(f"hqdn3d={ls:.4f}:{cs:.4f}:{lt:.4f}:{ct:.4f}")
    return result


def vivid_filters(job):
    if job.get("vivid_enabled") is not True:
        return []
    g=validate(job.get("vivid_values",{}))
    if job.get("cinematic_enabled") is True:
        c=cinematic_values(job)
        g.update(cinema_warmth=c["warmth"],cinema_cool=c["cool"],cinema_hdr=c["hdr"])
    # Cleanup and sharpness do not affect LUT generation or cache identity.
    color_values={k:value for k,value in g.items()
                  if k not in ("clarity","sharpness","denoise","chroma_noise","deblock","detail_protect")}
    key=hashlib.sha256(json.dumps(color_values,sort_keys=True).encode()).hexdigest()[:24]
    target=CACHE/("vivid_v2_"+key+".cube")
    if not target.is_file():
        atomic_write(target,cube(g))
    result=["lut3d=file="+filter_path(target)+":interp=tetrahedral","format=yuv420p"]
    cinema=job.get("cinematic_enabled") is True
    if g["clarity"]:
        result.append(f"unsharp=7:7:{g['clarity']*(.007 if cinema else .003):.3f}:7:7:0")
    if g["sharpness"]:
        if cinema:
            result.append(f"cas=strength={g['sharpness']*.008:.3f}:planes=1")
        else:
            result.append(f"unsharp=3:3:{g['sharpness']*.006:.3f}:3:3:0")
    return result
