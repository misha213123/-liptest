"""Publish only successfully finished MP4 files to a flat user folder."""
from __future__ import annotations
from datetime import datetime
import os
import re
import shutil
import uuid
from pathlib import Path


def clean_name(value, limit=90):
    # Windows path separators, reserved characters, control chars and dots.
    value=re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', " ", str(value or ""))
    value=re.sub(r"\s+", " ", value).strip(" .")
    return value[:limit].rstrip(" .")


def timestamp(seconds):
    seconds=max(0,int(seconds))
    return f"{seconds//3600:02d}-{seconds//60%60:02d}-{seconds%60:02d}"


def publish_final(source: Path, folder: Path, job: dict, start, end):
    folder.mkdir(parents=True,exist_ok=True)
    name=clean_name(job.get("export_title")) or f"Клип {timestamp(start)} — {timestamp(end)}"
    source_name=clean_name(job.get("export_source"),45)
    if source_name:
        name=source_name+" — "+name
    part=job.get("export_part")
    if type(part) is int and 1<=part<=9999:
        name=f"{part:03d} — "+name
    name=clean_name(name,140)
    stamp=datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    base=f"{name} — {stamp}"
    for attempt in range(100):
        suffix="" if not attempt else "-"+uuid.uuid4().hex[:6]
        target=folder/(base+suffix+".mp4")
        # Hard link avoids extra disk space on the same filesystem.
        try:
            os.link(source,target)
            return target.name
        except FileExistsError:
            continue
        except OSError:
            # Copy via exclusive temporary file; publish without replacing
            # any existing output. Windows rename fails if target exists.
            temp=folder/(".export-"+uuid.uuid4().hex+".tmp")
            try:
                with source.open("rb") as src,temp.open("xb") as dst:
                    shutil.copyfileobj(src,dst,1024*1024)
                if os.name=="nt":
                    temp.rename(target)
                else:
                    os.link(temp,target)
                return target.name
            except FileExistsError:
                continue
            finally:
                temp.unlink(missing_ok=True)
    raise RuntimeError("Не удалось выбрать уникальное имя готового ролика.")
