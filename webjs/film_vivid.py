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


def grade_rgb(rgb,g):
    # Luma-based tone curve with fixed endpoints, rather than a hard
    # brightness offset; this keeps highlight and black headroom.
    l=sum(x*w for x,w in zip(rgb,(.2126,.7152,.0722)))
    x=clip(l)**(100/g["gamma"])
    y=clip(x+4*g["brightness"]/100*x*(1-x)
           +2*(g["contrast"]/100-1)*x*(1-x)*(2*x-1)
           +4*g["shadows"]/100*x*(1-x)**3
           -4*g["highlights"]/100*x**3*(1-x))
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
    # Cleanup and sharpness do not affect LUT generation or cache identity.
    color_values={k:value for k,value in g.items()
                  if k not in ("clarity","sharpness","denoise","chroma_noise","deblock","detail_protect")}
    key=hashlib.sha256(json.dumps(color_values,sort_keys=True).encode()).hexdigest()[:24]
    target=CACHE/("vivid_v1_"+key+".cube")
    if not target.is_file():
        atomic_write(target,cube(g))
    result=["lut3d=file="+filter_path(target)+":interp=tetrahedral","format=yuv420p"]
    if g["clarity"]:
        result.append(f"unsharp=7:7:{g['clarity']*.003:.3f}:7:7:0")
    if g["sharpness"]:
        result.append(f"unsharp=3:3:{g['sharpness']*.006:.3f}:3:3:0")
    return result
