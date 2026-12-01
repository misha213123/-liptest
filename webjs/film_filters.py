"""Shared FFmpeg color look presets used by Film Studio export and thumbnails."""
from __future__ import annotations

TONES = {
    "neutral": [],
    "warm": ["colorbalance=rs=.045:gs=.009:bs=-.032"],
    "cool": ["colorbalance=rs=-.025:gs=.004:bs=.048"],
}

PRESETS = {
    "natural": {"gamma": 1.02, "brightness": 0, "contrast": 1.04,
                "saturation": 1.06, "tone": "neutral"},
    "vibrant": {"gamma": 1.07, "brightness": .025, "contrast": 1.11,
                "saturation": 1.23, "tone": "neutral"},
    "ultra": {"gamma": 1.10, "brightness": .040, "contrast": 1.17,
              "saturation": 1.28, "tone": "neutral"},
    # Full-reel cinematic look: saturated but preserves highlights and skin.
    # Designed to pair with FFmpeg's actual 30->60fps minterpolate.
    "smooth_vivid": {"gamma": 1.075, "brightness": .025, "contrast": 1.19,
                     "saturation": 1.29, "tone": "warm"},
    # Reference clip look: stronger contrast, warm skin tones, saturated color.
    # Actual FFmpeg filters, not fake HDR/4K.
    "reference": {"gamma": 1.055, "brightness": .015, "contrast": 1.18,
                  "saturation": 1.24, "tone": "warm"},
    "bright": {"gamma": 1.12, "brightness": .052, "contrast": 1.06,
               "saturation": 1.10, "tone": "neutral"},
    "cinema": {"gamma": 1.04, "brightness": .003, "contrast": 1.15,
               "saturation": 1.09, "tone": "warm"},
    "warm": {"gamma": 1.05, "brightness": .018, "contrast": 1.08,
             "saturation": 1.15, "tone": "warm"},
    "cool": {"gamma": 1.03, "brightness": .015, "contrast": 1.10,
             "saturation": 1.13, "tone": "cool"},
}


GRADE_PRESETS = {
  "ultra_hdr": {
    "gamma": 1.12,
    "brightness": 0.05,
    "contrast": 1.15,
    "saturation": 1.2,
    "grade_shadows": 20,
    "grade_highlights": 15,
    "grade_clarity": 25,
    "remove_grain": 5,
    "remove_blur": 55,
    "color_tone": "neutral"
  },
  "vivid_8k": {
    "gamma": 1.09,
    "brightness": 0.045,
    "contrast": 1.2,
    "saturation": 1.3,
    "grade_shadows": 15,
    "grade_highlights": 20,
    "grade_clarity": 35,
    "remove_grain": 4,
    "remove_blur": 65,
    "color_tone": "neutral"
  },
  "cinema_pro": {
    "gamma": 1.05,
    "brightness": 0.015,
    "contrast": 1.2,
    "saturation": 1.1,
    "grade_shadows": 8,
    "grade_highlights": 20,
    "grade_clarity": 15,
    "remove_grain": 5,
    "remove_blur": 45,
    "color_tone": "warm"
  },
  "natural_hd": {
    "gamma": 1.04,
    "brightness": 0.02,
    "contrast": 1.07,
    "saturation": 1.08,
    "grade_shadows": 8,
    "grade_highlights": 10,
    "grade_clarity": 15,
    "remove_grain": 4,
    "remove_blur": 45,
    "color_tone": "neutral"
  },
  "dark_recovery": {
    "gamma": 1.23,
    "brightness": 0.07,
    "contrast": 1.08,
    "saturation": 1.13,
    "grade_shadows": 35,
    "grade_highlights": 20,
    "grade_clarity": 18,
    "remove_grain": 10,
    "remove_blur": 40,
    "color_tone": "neutral"
  }
}

def resolve_grade(job):
    """Use one grading configuration for thumbnails and actual export."""
    name = job.get("grade_preset")
    if name is None:
        return job
    if name not in GRADE_PRESETS and name != "custom":
        raise ValueError("Неизвестный пресет цветокоррекции.")
    return {**GRADE_PRESETS.get(name, {}), **job, "advanced_grade": True}


def adapt_grade(job, source, start, end, top=0, bottom=0):
    """Estimate exposure once per clip. Constant settings avoid flicker.
    This is not a per-frame auto-exposure or HDR conversion.
    """
    job = resolve_grade(job)
    if not job.get("advanced_grade") or job.get("grade_adaptive") is not True:
        return job
    try:
        import cv2
        import numpy as np
        cap = cv2.VideoCapture(str(source))
        values = []
        try:
            if cap.isOpened():
                for fraction in (.12,.30,.50,.70,.88):
                    cap.set(cv2.CAP_PROP_POS_MSEC,(start+(end-start)*fraction)*1000)
                    ok,frame = cap.read()
                    if not ok or frame is None:
                        continue
                    height = frame.shape[0]
                    # Ignore letterbox edges during exposure analysis.
                    lo, hi = max(top,height//10), min(height-bottom,height-height//10)
                    if hi<=lo:
                        continue
                    gray = cv2.cvtColor(cv2.resize(frame[lo:hi],(160,90)),cv2.COLOR_BGR2GRAY)
                    mid, high = np.percentile(gray,(50,92))
                    if high<20:
                        continue
                    values.append((float(mid),float(high)))
        finally:
            cap.release()
        if len(values)<2:
            return {**job,"grade_adaptation":"Недостаточно кадров: применены ручные настройки"}
        mid, high = np.median(values,axis=0)
        lift = max(-.025,min(.035,(95-float(mid))*.00055))
        if high>220:
            lift = min(lift,0)
        extra_shadows = max(0,min(10,(85-float(mid))*.20))
        extra_highlights = max(0,min(10,(float(high)-205)*.25))
        return {**job,
                "brightness":max(-.20,min(.25,float(job.get("brightness",0))+lift)),
                "grade_shadows":min(40,_percent(job,"grade_shadows")+extra_shadows),
                "grade_highlights":min(40,_percent(job,"grade_highlights")+extra_highlights),
                "grade_adaptation":f"Автоэкспозиция клипа: яркость {lift:+.3f}, тени +{extra_shadows:.0f}%, света +{extra_highlights:.0f}%"}
    except Exception:
        return {**job,"grade_adaptation":"Автоэкспозиция недоступна: применены ручные настройки"}


def tone_curve(gamma, brightness, contrast, shadows, highlights):
    """A bounded luma LUT, anchored at black and white. Preserve headroom
    instead of adding a hard offset that clips highlights or crushes blacks.
    FFmpeg minval/maxval account for the component range/bit depth.
    """
    x = "ld(0)"
    curve = (f"{x}+{4*brightness:.5f}*{x}*(1-{x})"
             f"+{2*(contrast-1):.5f}*{x}*(1-{x})*(2*{x}-1)"
             f"+{4*shadows:.5f}*{x}*pow(1-{x},3)"
             f"-{4*highlights:.5f}*pow({x},3)*(1-{x})")
    expr = (f"st(0,pow(clip((val-minval)/(maxval-minval),0,1),{1/gamma:.6f}));"
            f"clip(minval+(maxval-minval)*({curve}),minval,maxval)")
    return f"lutyuv=y='{expr}'"


def _percent(job: dict, key: str, default: int = 0) -> float:
    """Return a safe, finite 0..100 slider value (no arbitrary FFmpeg flags)."""
    import math
    try:
        value = float(job.get(key, default))
    except (ValueError, TypeError) as exc:
        raise ValueError(f"Некорректный параметр улучшения: {key}") from exc
    if not math.isfinite(value):
        raise ValueError(f"Некорректный параметр улучшения: {key}")
    return min(100.0, max(0.0, value))


def restoration_filters(job: dict, preview: bool = False) -> tuple[list[str], list[str]]:
    """Return pre-color and post-color restoration filters.

    These are REAL FFmpeg filters, not Topaz proprietary models:
    deblock = compressed block-artifact reduction
    hqdn3d = spatial/temporal denoise
    unsharp (3x3) = local microdetail/clarity
    unsharp (5x5) = edge sharpening
    noise = intentional grain to reduce plasticky appearance.
    """
    pre, post = [], []
    artifacts = _percent(job, "artifact_reduction")
    denoise = _percent(job, "denoise")
    detail = _percent(job, "microdetail")
    sharpen = _percent(job, "sharpen", 36)
    grain = _percent(job, "film_grain")

    if artifacts > 0:
        alpha = .018 + .075 * artifacts / 100
        beta = .009 + .055 * artifacts / 100
        gamma = .009 + .045 * artifacts / 100
        delta = .008 + .045 * artifacts / 100
        pre.append(
            "deblock=filter=strong:block=8:"
            f"alpha={alpha:.3f}:beta={beta:.3f}:"
            f"gamma={gamma:.3f}:delta={delta:.3f}"
        )
    if denoise > 0:
        # Mild maximum strength so faces do not turn into plastic.
        level = denoise / 100
        pre.append(
            f"hqdn3d={.5 + 4.5 * level:.2f}:"
            f"{.4 + 3.2 * level:.2f}:"
            f"{.8 + 5 * level:.2f}:"
            f"{.6 + 4 * level:.2f}"
        )
    if detail > 0:
        post.append(f"unsharp=3:3:{(.60 * detail / 100):.3f}:3:3:0")
    if sharpen > 0:
        # Modest defaults; avoid aggressive halos on subtitles and faces.
        post.append(f"unsharp=5:5:{(.90 * sharpen / 100):.3f}:5:5:0")
    if grain > 0:
        post.append(f"noise=alls={.5 + 6.5 * grain / 100:.2f}:allf=t+u")
    return pre, post


def manual_cleanup_filters(job: dict) -> tuple[list[str], list[str]]:
    """Independent non-neural cleanup, zero disables each control."""
    grain = _percent(job, "remove_grain") / 100
    blur = _percent(job, "remove_blur") / 100
    pre, post = [], []
    if grain:
        # Strong spatial cleanup with edge-preserving non-local means.
        pre.append(f"nlmeans=s={1 + 9 * grain:.2f}:p=7:r=11")
    if blur:
        # Two bounded spatial scales; no claim of recovering lost detail.
        post.append(f"unsharp=5:5:{1.8 * blur:.3f}:5:5:0")
        post.append(f"unsharp=3:3:{.65 * blur:.3f}:3:3:0")
    return pre, post


def clean_hd_filters(job: dict) -> tuple[list[str], list[str]]:
    """Detail-first cleanup: conservative denoise and native-resolution clarity.
    Avoid wiping out skin texture in already compressed 480p/720p material.
    Thumbnail and export use the same filters; never add artificial grain.
    """
    job = resolve_grade(job)
    grain = _percent(job, "remove_grain") / 100
    blur = _percent(job, "remove_blur") / 100
    pre, post = [], []
    if grain:
        # High temporal strengths smear faces across frames. Cap luma denoise
        # at a conservative level even at 100%; prioritize texture over wax.
        pre.append(f"hqdn3d={3*grain:.2f}:{2.5*grain:.2f}:{3.5*grain:.2f}:{3*grain:.2f}")
    if blur:
        # Sharpen real source pixels before upscale; avoid amplifying the
        # interpolation softness by trying to sharpen only the 4K output.
        pre.append(f"unsharp=3:3:{.95*blur:.3f}:3:3:0")
    if job.get("advanced_grade"):
        clarity = _percent(job, "grade_clarity") / 100
        if clarity:
            pre.append(f"unsharp=7:7:{.42*clarity:.3f}:7:7:0")
    # Disable legacy sharpness and grain defaults; use shared grading below.
    post.extend(color_filters({**job, "clean_hd": False, "remove_grain": 0,
                               "remove_blur": 0, "artifact_reduction": 0,
                               "denoise": 0, "microdetail": 0,
                               "sharpen": 0, "film_grain": 0}))
    cas = _percent(job, "cas_strength") / 100
    if cas:
        # Contrast adaptive sharpening on luma only, after scaling/grading.
        # Replaces the second unsharp pass rather than stacking sharpening.
        post.append(f"cas=strength={cas:.3f}:planes=1")
    elif blur:
        # Light output edge refinement, not a second aggressive sharpening.
        post.append(f"unsharp=5:5:{.40*blur:.3f}:5:5:0")
    return pre, post


def color_filters(job: dict, ai_enabled: bool = False, preview: bool = False) -> list[str]:
    job = resolve_grade(job)
    if job.get("clean_hd") is True:
        pre, post = clean_hd_filters(job)
        return pre + post
    cleanup_pre, cleanup_post = manual_cleanup_filters(job)
    if not bool(job.get("enhance", True)):
        return cleanup_pre + cleanup_post
    def bounded(key, default, minimum, maximum):
        import math
        try:
            value = float(job.get(key, default))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Некорректная цветовая настройка: {key}") from exc
        if not math.isfinite(value):
            raise ValueError(f"Некорректная цветовая настройка: {key}")
        return min(maximum, max(minimum, value))
    # User-requested pro range; very high values intentionally cause aggressive
    # grading, so the preview should be checked before final export.
    gamma = bounded("gamma", 1.05, .60, 1.60)
    saturation = bounded("saturation", 1.10, .50, 2.50)
    brightness = bounded("brightness", .02, -.20, .25)
    contrast = bounded("contrast", 1.06, .50, 1.80)
    tone = str(job.get("color_tone") or "neutral").lower()
    if tone not in TONES:
        raise ValueError("Unknown color tone: " + tone)
    before, after = restoration_filters(job, preview=preview)
    if cleanup_pre:
        before = [f for f in before if not f.startswith("hqdn3d=")]
    if cleanup_post:
        after = [f for f in after if not f.startswith("unsharp=")]
    if cleanup_pre:
        after = [f for f in after if not f.startswith("noise=")]
    if job.get("advanced_grade"):
        shadows = min(.40, _percent(job, "grade_shadows") / 100)
        highlights = min(.40, _percent(job, "grade_highlights") / 100)
        grading = [tone_curve(gamma, brightness, contrast, shadows, highlights),
                   f"eq=saturation={saturation:.3f}"]
    else:
        grading = [f"eq=brightness={brightness:.3f}:gamma={gamma:.3f}:"
                   f"contrast={contrast:.3f}:saturation={saturation:.3f}"]
    filters = cleanup_pre + before + grading
    filters += TONES[tone]
    if job.get("lut_id") and job.get("lut_id") != "off":
        from film_luts import lut_filters
        filters += lut_filters(job)
    filters += cleanup_post + after
    return filters


def ultra_detail_filters(job: dict) -> list[str]:
    """Optional RGB dodge/burn approximation of the layered video tutorial.

    Colored Canny edges with soft blur form the dodge layer; inverted
    monochrome edges form the burn layer. Masks are bounded so bright and
    dark areas are not clipped wholesale. This is not CapCut proprietary
    Neon or Sketch processing. One input, one output, no temporary encode.
    """
    if job.get("ultra_detail") is not True:
        return []
    dodge = _percent(job, "ultra_dodge", 65) / 100
    burn = _percent(job, "ultra_burn", 31) / 100
    sharp = _percent(job, "ultra_sharp", 51) / 100
    filters = []
    if dodge or burn:
        filters.append(
            "format=gbrp,split=3[ud_base][ud_light][ud_dark];"
            "[ud_light]edgedetect=low=0.035:high=0.12:mode=canny:planes=r+g+b,"
            "gblur=sigma=1.2,lutrgb=r='val*0.55':g='val*0.55':b='val*0.55'[ud_neon];"
            "[ud_dark]edgedetect=low=0.035:high=0.12:mode=wires,gblur=sigma=0.9,"
            "format=gbrp,lutrgb=r='255-val*0.45':g='255-val*0.45':b='255-val*0.45'[ud_sketch];"
            f"[ud_base][ud_neon]blend=all_mode=dodge:all_opacity={dodge:.3f}[ud_lit];"
            f"[ud_lit][ud_sketch]blend=all_mode=burn:all_opacity={burn:.3f},format=yuv420p"
        )
    if sharp:
        filters.append(f"unsharp=5:5:{.9*sharp:.3f}:5:5:0")
    return filters
