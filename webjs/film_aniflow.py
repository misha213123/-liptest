"""Optional Aniflow shader integration. No separate app, no new interpolation.
Pinned upstream shaders retain their original licenses. Only selected assets
are downloaded and checked against the Git blob hashes.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from film_luts import PACKS, verified_file, atomic_write, filter_path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "output" / "film_aniflow"
ASSETS = json.loads(r'''{"LICENSES/GPL-3.0.txt":{"sha":"f288702d2fa16d3cdf0035b15a9fcbc552cd88e7","size":35149},"LICENSES/LGPL-3.0.txt":{"sha":"0a041280bd00a9d068f503b8ee7ce35214bd24a1","size":7652},"THIRD-PARTY.md":{"sha":"da3673d5b05d00f176c0ff6238dcbc416f3f2c91","size":4502},"shaders/Anime4K_AutoDownscalePre_x2.glsl":{"sha":"3e381373dc531160a0c876bc1a5675738fdb0cce","size":1560},"shaders/Anime4K_AutoDownscalePre_x4.glsl":{"sha":"1c4d421b2e4c42902b23ea62c18f8bdaaee280c7","size":1568},"shaders/Anime4K_Clamp_Highlights.glsl":{"sha":"71dcf7344a7757c82867949164c650095a7b9735","size":2795},"shaders/Anime4K_Restore_CNN_M.glsl":{"sha":"7f5ea9d87da38b7db82a5e115c5fd0980ed72f5e","size":35916},"shaders/Anime4K_Restore_CNN_Soft_M.glsl":{"sha":"2da72cb2bac3a62a53b7ccea51d0189e93eebaed","size":36016},"shaders/Anime4K_Restore_CNN_Soft_VL.glsl":{"sha":"74d4f4ca55e1901e5a8216af487be3ffd459f60a","size":144204},"shaders/Anime4K_Restore_CNN_VL.glsl":{"sha":"0810c8d5691f5ea4bfb6dcf85c02fdb703e2dbb6","size":144075},"shaders/Anime4K_Upscale_CNN_x2_M.glsl":{"sha":"156c6bdd3b80a6c784ddf6655493bb35337cc0ec","size":37685},"shaders/Anime4K_Upscale_CNN_x2_VL.glsl":{"sha":"c562e6e02d54b6313313ff5aa971dda9c4148676","size":146743},"shaders/Anime4K_Upscale_Denoise_CNN_x2_VL.glsl":{"sha":"ac122b9a14b36b42c233dee0f063183b234d5b39","size":146811},"shaders/FSRCNNX_x2_16-0-4-1.glsl":{"sha":"b773d3f4ebe151c62919ef65f00d7107a6a5fd97","size":246868},"shaders/FSRCNNX_x2_8-0-4-1.glsl":{"sha":"873b29809155f817fb9f282c2220b4cd1ae92bfb","size":71296},"shaders/KrigBilateral.glsl":{"sha":"d7f39734d6aff4c0989f32a4530b1b010e64bda3","size":12188},"shaders/adaptive-sharpen.glsl":{"sha":"f496fcc10f7e9602ff9fd12f6ab4930ffb3ac470","size":10446}}''')
MODES = json.loads(r'''{"fsrcnn_fast":{"label":"FSRCNNX x2 8 + Krig · быстрый","shaders":["FSRCNNX_x2_8-0-4-1.glsl","KrigBilateral.glsl"]},"fsrcnn_hq":{"label":"FSRCNNX x2 16 + Krig · качество","shaders":["FSRCNNX_x2_16-0-4-1.glsl","KrigBilateral.glsl"]},"fsrcnn_sharp":{"label":"FSRCNNX x2 16 + Krig + Sharpen","shaders":["FSRCNNX_x2_16-0-4-1.glsl","KrigBilateral.glsl","adaptive-sharpen.glsl"]},"anime_a":{"label":"Anime4K A · 1080p","shaders":["Anime4K_Clamp_Highlights.glsl","Anime4K_Restore_CNN_VL.glsl","Anime4K_Upscale_CNN_x2_VL.glsl"]},"anime_b":{"label":"Anime4K B · мягкий источник","shaders":["Anime4K_Clamp_Highlights.glsl","Anime4K_Restore_CNN_Soft_VL.glsl","Anime4K_Upscale_CNN_x2_VL.glsl"]},"anime_c":{"label":"Anime4K C · шумный источник","shaders":["Anime4K_Clamp_Highlights.glsl","Anime4K_Upscale_Denoise_CNN_x2_VL.glsl"]},"anime_aa":{"label":"Anime4K A+A · тяжёлый","shaders":["Anime4K_Clamp_Highlights.glsl","Anime4K_Restore_CNN_VL.glsl","Anime4K_Upscale_CNN_x2_VL.glsl","Anime4K_Restore_CNN_M.glsl","Anime4K_AutoDownscalePre_x2.glsl","Anime4K_AutoDownscalePre_x4.glsl","Anime4K_Upscale_CNN_x2_M.glsl"]},"anime_bb":{"label":"Anime4K B+B · тяжёлый","shaders":["Anime4K_Clamp_Highlights.glsl","Anime4K_Restore_CNN_Soft_VL.glsl","Anime4K_Upscale_CNN_x2_VL.glsl","Anime4K_AutoDownscalePre_x2.glsl","Anime4K_AutoDownscalePre_x4.glsl","Anime4K_Restore_CNN_Soft_M.glsl","Anime4K_Upscale_CNN_x2_M.glsl"]},"anime_ca":{"label":"Anime4K C+A · тяжёлый","shaders":["Anime4K_Clamp_Highlights.glsl","Anime4K_Upscale_Denoise_CNN_x2_VL.glsl","Anime4K_AutoDownscalePre_x2.glsl","Anime4K_AutoDownscalePre_x4.glsl","Anime4K_Restore_CNN_M.glsl","Anime4K_Upscale_CNN_x2_M.glsl"]},"anime_aa_sharp":{"label":"Anime4K A+A + Sharpen · тяжёлый","shaders":["Anime4K_Clamp_Highlights.glsl","Anime4K_Restore_CNN_VL.glsl","Anime4K_Upscale_CNN_x2_VL.glsl","Anime4K_Restore_CNN_M.glsl","Anime4K_AutoDownscalePre_x2.glsl","Anime4K_AutoDownscalePre_x4.glsl","Anime4K_Upscale_CNN_x2_M.glsl","adaptive-sharpen.glsl"]},"anime_a_sharp":{"label":"Anime4K A + Sharpen","shaders":["Anime4K_Clamp_Highlights.glsl","Anime4K_Restore_CNN_VL.glsl","Anime4K_Upscale_CNN_x2_VL.glsl","adaptive-sharpen.glsl"]}}''')


def _asset(name):
    item=ASSETS[name]
    return verified_file(PACKS["aniflow"],name,item["sha"],item["size"],CACHE/name)


def shader_chain(mode):
    pack=PACKS["aniflow"]
    verified_file(pack,"LICENSE",pack["license_sha"],100000,CACHE/"LICENSE")
    _asset("THIRD-PARTY.md")
    if mode.startswith("fsrcnn"):
        for license in ("LICENSES/GPL-3.0.txt","LICENSES/LGPL-3.0.txt"):
            _asset(license)
    parts=[_asset("shaders/"+name) for name in MODES[mode]["shaders"]]
    data=b"\n\n".join(parts)+b"\n"
    target=CACHE/"chains"/(mode+"_"+hashlib.sha256(data).hexdigest()[:16]+".glsl")
    if not target.is_file() or target.read_bytes()!=data:
        atomic_write(target,data)
    return target


def scaling_filter(job,w,h):
    mode=str(job.get("aniflow_mode") or "off")
    if mode!="off" and mode not in MODES:
        raise ValueError("Неизвестный режим Aniflow.")
    if mode=="off" and job.get("aniflow_deband") is not True:
        return f"scale={w}:{h}:flags=lanczos"
    graph=f"libplacebo=w={int(w)}:h={int(h)}:format=yuv420p"
    if mode!="off":
        graph+=":custom_shader_path="+filter_path(shader_chain(mode))
    if job.get("aniflow_deband") is True:
        graph+=":deband=true"
    return graph


def uses_aniflow(command):
    return any(isinstance(arg,str) and "libplacebo=" in arg for arg in command)


def gpu_command(command):
    if not uses_aniflow(command) or "-init_hw_device" in command:
        return command
    # Prefer the dedicated NVIDIA GPU, not the integrated Radeon or software
    # Vulkan implementation. Users without NVIDIA can use the normal CPU path.
    return command[:1]+["-init_hw_device","vulkan=filmvk:NVIDIA",
                         "-filter_hw_device","filmvk"]+command[1:]


def preflight(ffmpeg, graph):
    """Run the actual chosen shader at a small size before a long render."""
    if not graph.startswith("libplacebo="):
        return
    import re
    small=re.sub(r"^libplacebo=w=\d+:h=\d+", "libplacebo=w=256:h=144", graph)
    args=gpu_command([ffmpeg,"-hide_banner","-loglevel","warning","-nostdin",
                      "-f","lavfi","-i","testsrc2=size=128x72:rate=5",
                      "-vf",small,"-frames:v","2","-f","null","-"])
    try:
        proc=subprocess.run(args,capture_output=True,text=True,encoding="utf-8",
                            errors="replace",timeout=60,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        if proc.returncode or re.search(r"failed.*shader|shader.*failed|error compiling",proc.stderr,re.I):
            raise RuntimeError(proc.stderr[-1200:])
    except Exception as exc:
        raise RuntimeError("Aniflow: проверка GPU не прошла. Нужен FFmpeg с libplacebo и Vulkan на NVIDIA. "
                           "Выбери обычное масштабирование, если режим недоступен. "+str(exc)[-900:]) from exc
