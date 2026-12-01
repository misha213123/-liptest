"""Machine-readable render telemetry, independent of the diagnostic log."""
import json
import math


def event(kind, **data):
    print("[render-ui] "+json.dumps({"kind":kind,**data},ensure_ascii=False,allow_nan=False),flush=True)


def phase(key, title, device=""):
    event("phase",key=key,title=title,device=device)


def attempt(device):
    event("attempt",device=device)


def metrics(done,total,elapsed,unit="seconds",fps=None):
    if not all(math.isfinite(x) for x in (done,total,elapsed)) or total<=0 or elapsed<0:
        return
    done=max(0,min(done,total))
    fps=fps if fps is not None and math.isfinite(fps) and fps>=0 else None
    event("metrics",done=round(done,3),total=round(total,3),elapsed=round(elapsed,3),unit=unit,fps=fps)
