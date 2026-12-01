"""Select the largest feasible set of dialogue-complete, disjoint clips.

Phrase endings are estimated from recognized words and pauses, not semantic
proof of scene completion. Do not cut at arbitrary word edges to fill a quota.
"""
from __future__ import annotations
import bisect
import math
import re
from collections import defaultdict


class PhraseEnds:
    def __init__(self, boundaries):
        self.b=boundaries
        self.ends=[]
        self.starts=[0.]
        self.words=boundaries.words
        for i,(a,b,word) in enumerate(self.words):
            if i+1<len(self.words):
                nxt=self.words[i+1][0]
                gap=nxt-b
                sentence=word.rstrip('»"”’)').endswith(('.', '!', '?', '…'))
                if gap<.65 and not (sentence and gap>=.18):
                    continue
                end=math.ceil((b+min(.45,gap/2))*100)/100
                if end<=nxt and boundaries.safe(end):
                    self.ends.append(end)
                st=math.floor(max(b,nxt-min(.25,gap/2))*100)/100
                if boundaries.safe(st):
                    self.starts.append(st)
            else:
                end=min(boundaries.duration,math.ceil((b+.45)*100)/100)
                if boundaries.safe(end):
                    self.ends.append(end)
        self.ends=sorted(set(self.ends))
        self.starts=sorted(set(self.starts))

    def between(self, points, lo, hi):
        return points[bisect.bisect_left(points,lo-1e-6):bisect.bisect_right(points,hi+1e-6)]

    def adjust(self, raw, minimum, maximum, ending):
        if not isinstance(raw,dict):return None
        try:
            a,z=float(raw["start"]),float(raw["end"])
            payoff=float(raw["payoff"]) if "payoff" in raw else None
        except (KeyError,ValueError,TypeError):return None
        if not all(map(math.isfinite,(a,z))) or not 0<=a<z<=self.b.duration+2:
            return None
        if payoff is not None and (not math.isfinite(payoff) or not a<=payoff<=z):
            return None
        z=min(z,self.b.duration)
        tail=1.5 if ending=="complete" else .7
        # Older cached selections do not carry a payoff timestamp. Do not
        # invent one or unnecessarily extend an already safe ending.
        earliest_end=z if payoff is None else min(self.b.duration,payoff+tail)
        latest_start=z if payoff is None else payoff
        # Prefer extending to the next true phrase ending. Never move before
        # the proposed ending or the payoff to squeeze a scene into the limit.
        lo=max(z-.01,earliest_end)
        choices=[]
        for end in self.between(self.ends,lo,min(self.b.duration,z+20)):
            starts=self.between(self.starts,max(0,a-8,end-maximum),min(a+5,end-minimum,latest_start))
            if starts:
                start=min(starts,key=lambda x:abs(x-a))
                choices.append((abs(start-a)*1.3+max(0,end-z),start,end))
        if not choices:return None
        _,start,end=min(choices)
        return {**raw,"start":start,"end":end,"boundary":"phrase_pause"}

    def local_candidates(self, minimum, maximum):
        # Generate real windows from the same cached transcript, no API.
        # Rank dialogue density, expressive punctuation and ending pauses.
        result=[]
        for end in self.ends:
            lo,hi=end-maximum,end-minimum
            starts=self.between(self.starts,max(0,lo),hi)
            if not starts:continue
            for target in (end-minimum,end-(minimum+maximum)/2,end-maximum):
                start=min(starts,key=lambda x:abs(x-target))
                i=bisect.bisect_left(self.b.starts,start)
                j=bisect.bisect_left(self.b.starts,end)
                words=self.words[i:j]
                if len(words)<6:continue
                density=len(words)/max(1,end-start)
                expressive=sum(w.rstrip('»"').endswith(('!','?')) for _,_,w in words)
                score=min(70,35+round(min(4,density)*6)+min(10,expressive*2))
                quote=" ".join(w for _,_,w in words[:9]).strip()
                title=" ".join(w for _,_,w in words[:6]).strip()[:75]
                result.append({"start":start,"end":end,"score":score,
                    "duration":round(end-start,2),"title":title or "Момент из диалога",
                    "reason":"Локальный отбор по расшифровке: плотность диалога и пауза после фразы. Смысловую развязку проверь в предпросмотре.",
                    "category":"dialogue","quote":quote,"boundary":"phrase_pause",
                    "selection_source":"local"})
        return result


def select_complete(candidates, count, mode):
    # Weighted interval scheduling with a cardinality cap. Unlike greedy
    # selection, one long highly scored clip cannot needlessly exclude two
    # valid shorter clips when a larger set exists.
    unique={}
    for item in candidates:
        key=(item["start"],item["end"])
        quality=(item.get("selection_source")!="local",item["score"])
        old=unique.get(key)
        if old is None or quality>(old.get("selection_source")!="local",old["score"]):
            unique[key]=item
    candidates=list(unique.values())
    if mode=="story":
        groups=defaultdict(list)
        for item in candidates:
            thread=" ".join(str(item.get("thread","")).casefold().split())
            if thread:groups[thread].append(item)
        if groups:
            plans=[select_complete(group,count,"series") for group in groups.values()]
            return max(plans,key=lambda x:(len(x),sum(i["score"] for i in x)))
        candidates=[x for x in candidates if x.get("selection_source")!="local"]
        count=min(count,1)
    ordered=sorted(candidates,key=lambda x:(x["end"],x["start"]))
    ends=[x["end"] for x in ordered]
    # tuple(count, AI-ranked count, total score, indexes); lexicographic
    # objective fills feasible slots first, then prefers cached/model scores.
    dp=[[(0,0,0,())]*(count+1)]
    for i,item in enumerate(ordered):
        prev=bisect.bisect_right(ends,item["start"]+1e-7,0,i)
        row=dp[-1].copy()
        for k in range(1,count+1):
            n,ai,score,indices=dp[prev][k-1]
            take=(n+1,ai+int(item.get("selection_source")!="local"),score+item["score"],indices+(i,))
            if take[:3]>row[k][:3]:row[k]=take
        dp.append(row)
    result=[dict(ordered[i]) for i in dp[-1][count][3]]
    if mode not in ("series","story"):
        result.sort(key=lambda x:(x.get("selection_source")=="local",-x["score"],x["start"]))
    for i,item in enumerate(result,1):
        item["rank"]=i
        if mode in ("series","story"):item["part"]=i
    return result
