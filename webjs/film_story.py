"""Dialogue-aware scene boundaries and chronological episode plans.

Scene cuts are visual transition hints, not visual semantic recognition.
Full-episode mode never calls a cloud API and never skips source time.
"""
from __future__ import annotations

import bisect
import math
import re
from collections import defaultdict


def scene_times(source, ffmpeg, run):
    result = run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info",
                  "-i", str(source), "-an", "-vf",
                  "fps=4,scale=160:-2,select='gt(scene,0.28)',showinfo",
                  "-f", "null", "-"], timeout=1800)
    return sorted(set(float(x) for x in re.findall(
        r"pts_time:([0-9]+(?:\.[0-9]+)?)", result.stderr or "")))


def pause_times(source, ffmpeg, run):
    """Estimate quiet audio intervals locally when there is no transcript."""
    result = run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "info",
                  "-i", str(source), "-vn", "-af",
                  "silencedetect=noise=-32dB:d=0.35", "-f", "null", "-"],
                 timeout=1200)
    pauses = []
    for end, length in re.findall(r"silence_end:\s*([0-9.]+)\s*\|\s*silence_duration:\s*([0-9.]+)", result.stderr or ""):
        pauses.append(float(end)-float(length)/2)
    return pauses


class Boundaries:
    def __init__(self, words, duration, scenes=(), pauses=()):
        self.duration = duration
        clean = []
        for word in words:
            try:
                a, b = float(word["start"]), float(word["end"])
                if math.isfinite(a) and math.isfinite(b) and 0 <= a < b <= duration + 1:
                    clean.append((a, min(b, duration), str(word.get("word", ""))))
            except (TypeError, ValueError, KeyError):
                continue
        self.words = sorted(clean)
        self.starts = [a for a, b, text in self.words]
        self.max_ends = []
        for a,b,text in self.words:
            self.max_ends.append(max(b, self.max_ends[-1] if self.max_ends else 0))
        self.points = {0.0: 4, round(duration, 2): 4}
        for i, (a,b,text) in enumerate(self.words):
            if i+1 == len(self.words):
                self.add(b, 3)
                continue
            next_start = self.words[i+1][0]
            gap = next_start-b
            if gap >= .3:
                self.add((b+next_start)/2, 4 if gap >= .7 else 2)
                self.add(b, 2)
                self.add(next_start, 2)
            elif gap >= 0 and text.rstrip('»"').endswith((".", "!", "?", "…")):
                self.add(b, 3)
        for t in scenes:
            self.add(t, 3)
        for t in pauses:
            self.add(t, 4)
        self.times = sorted(self.points)

    def safe(self, t):
        index = bisect.bisect_left(self.starts, t)-1
        return index < 0 or self.max_ends[index] <= t + .00001

    def add(self, t, strength):
        t = round(float(t), 2)
        if 0 <= t <= self.duration and self.safe(t):
            self.points[t] = max(strength, self.points.get(t, 0))

    def nearest(self, target, low, high):
        if high < low:
            return None
        a, b = bisect.bisect_left(self.times, low), bisect.bisect_right(self.times, high)
        choices = self.times[a:b]
        if choices:
            return min(choices, key=lambda x: abs(x-target)-self.points[x]*1.3)
        # When the scene has no detectable pause, fall back to a real word
        # edge rather than slicing a word, provided it fits the duration.
        i = bisect.bisect_left(self.starts, low)
        j = bisect.bisect_right(self.starts, high)
        edges = [round(x,2) for x in self.starts[i:j] if self.safe(round(x,2)) and low <= round(x,2) <= high]
        if i:
            end = self.words[i-1][1]
            end = math.ceil(end*100)/100
            if low <= end <= high and self.safe(end):
                edges.append(end)
        if edges:
            return round(min(edges,key=lambda x:abs(x-target)),2)
        return None


def adjust_candidate(raw, boundaries, minimum, maximum, ending):
    """Keep the payoff, add reaction/context and snap to real boundaries."""
    if not isinstance(raw, dict):
        return None
    try:
        start, end = float(raw["start"]), float(raw["end"])
        payoff = float(raw["payoff"])
    except (ValueError,TypeError,KeyError):
        return None
    if not all(map(math.isfinite,(start,end,payoff))) or not 0 <= start < end <= boundaries.duration+2:
        return None
    if not start <= payoff <= end:
        return None
    end = min(end,boundaries.duration)
    # Prefer context before the proposed start, without using the previous scene.
    start2 = boundaries.nearest(start, max(0,start-7,end-maximum), min(start+1,end-minimum))
    if start2 is None:
        start2 = start
    # Never move an ending backwards over the model's identified payoff.
    # Allow a small natural extension after it, inside the user's max length.
    tail = 2.0 if ending == "complete" else 1.0
    low = max(start2+minimum, min(boundaries.duration, payoff+tail),end-1)
    high = min(boundaries.duration,start2+maximum,end+18)
    end2 = boundaries.nearest(max(end,payoff+tail),low,high)
    if end2 is None:
        # A proposed ending is acceptable only if no spoken word is cut.
        if low <= end <= high and boundaries.safe(end):
            end2 = end
        else:
            return None
    if not boundaries.safe(start2) or not boundaries.safe(end2):
        return None
    return {**raw,"start":round(start2,2),"end":round(end2,2),
            "boundary":"pause_or_cut" if end2 in boundaries.points else "word_edge"}


def full_episode(duration, minimum, maximum, boundaries):
    """Partition the whole episode with no holes/overlaps; prefer nearby cuts."""
    duration = round(duration,2)
    if duration <= maximum:
        count = 1
    else:
        lower = math.ceil(duration/maximum)
        upper = max(lower,math.floor(duration/minimum))
        count = min(upper,max(lower,round(duration/((minimum+maximum)/2))))
    effective_min = min(minimum,duration/count)
    parts = []
    start = 0.0
    for i in range(count):
        remaining = count-i-1
        forced = False
        if not remaining:
            end = duration
        else:
            low = max(start+effective_min,duration-remaining*maximum)
            high = min(start+maximum,duration-remaining*effective_min)
            target = start+(duration-start)/(remaining+1)
            end = boundaries.nearest(target,low,high)
            if end is None:
                end = round(min(high,max(low,target)),2)
                forced = True
        end = round(end,2)
        parts.append({"start":start,"end":end,"duration":round(end-start,2),
                      "title":f"Часть {i+1:03d}","rank":i+1,"part":i+1,
                      "score":None,"category":"episode",
                      "reason":"Последовательное продолжение серии. " +
                          ("Внимание: нет обнаруженной естественной границы в допустимой длительности." if forced else "Граница выбрана по доступным локальным признакам."),
                      "quote":"","boundary":"forced" if forced else "local"})
        start=end
    return parts


def select_story(candidates, count, mode):
    """Avoid overlaps; story mode uses one model-labelled storyline."""
    if mode == "story":
        groups=defaultdict(list)
        for item in candidates:
            thread = " ".join(str(item.get("thread","")).casefold().split())
            if thread:
                groups[thread].append(item)
        if groups:
            candidates=max(groups.values(),key=lambda g:(sum(sorted((x["score"] for x in g),reverse=True)[:count]),len(g)))
        else:
            # Do not silently mix unrelated arcs.
            candidates=sorted(candidates,key=lambda x:-x["score"])[:1]
    if mode == "series":
        # Prefer a coherent chronological chain over isolated viral scores.
        ordered = sorted(candidates,key=lambda x:(x["start"],x["end"]))[:200]
        dp = {}
        for j,item in enumerate(ordered):
            dp[(1,j)] = (item["score"],[j])
            for i,previous in enumerate(ordered[:j]):
                if previous["end"] > item["start"]:
                    continue
                gap = item["start"]-previous["end"]
                same = bool(item.get("thread")) and str(item["thread"]).casefold().strip()==str(previous.get("thread","")).casefold().strip()
                bonus = (16 if same else 0) + max(0,14-gap/3) - min(35,gap/8)
                for k in range(1,count):
                    if (k,i) not in dp:
                        continue
                    score,chain = dp[(k,i)]
                    proposed = score+item["score"]+bonus
                    if (k+1,j) not in dp or proposed>dp[(k+1,j)][0]:
                        dp[(k+1,j)]=(proposed,chain+[j])
        if dp:
            _, chain=max(dp.values(),key=lambda x:x[0])
            result=[dict(ordered[j]) for j in chain]
            for i,item in enumerate(result,1):
                item.update(rank=i,part=i)
            return result
    result=[]
    for item in sorted(candidates,key=lambda x:(-x["score"],x["start"])):
        if any(item["start"] < x["end"] and item["end"] > x["start"] for x in result):
            continue
        result.append(dict(item))
        if len(result)>=count:
            break
    if mode in ("series","story"):
        result.sort(key=lambda x:x["start"])
    for i,item in enumerate(result,1):
        item["rank"]=i
        if mode in ("series","story"):
            item["part"]=i
    return result
