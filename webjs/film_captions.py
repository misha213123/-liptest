"""Reusable ASS caption styles for Film & Series Studio.

Templates are exposed in Film Studio and rendered into the actual MP4.
The CSS preview in film.html mirrors these names, but it remains illustrative
until speech recognition produces the real timed words.
"""
from __future__ import annotations

import math
import re
import unicodedata
from pathlib import Path

STYLES = {
    "bold": {"font": "Arial", "factor": 0.074, "color": "&H00FFFFFF",
             "secondary": "&H0000FFFF", "outline": "&H00101010",
             "bold": 1, "border": 1, "thickness": 4, "shadow": 2, "uppercase": True},
    "karaoke": {"font": "Arial", "factor": 0.068, "color": "&H0000FFFF",
                "secondary": "&H00FFFFFF", "outline": "&H00101010",
                "bold": 1, "border": 1, "thickness": 4, "shadow": 2, "uppercase": False},
    "cinema": {"font": "Segoe UI", "factor": 0.056, "color": "&H00FFFFFF",
               "secondary": "&H0000FFFF", "outline": "&H00181818",
               "bold": 0, "border": 1, "thickness": 2, "shadow": 2, "uppercase": False},
    "minimal": {"font": "Segoe UI", "factor": 0.063, "color": "&H00FFFFFF",
                "secondary": "&H0000FFFF", "outline": "&H00191919",
                "bold": 1, "border": 1, "thickness": 1, "shadow": 1, "uppercase": False},
    "boxed": {"font": "Arial", "factor": 0.061, "color": "&H00FFFFFF",
              "secondary": "&H0000FFFF", "outline": "&H00161616",
              "bold": 1, "border": 3, "thickness": 2, "shadow": 0, "uppercase": False},
}

STYLES.update({
    "gold": {**STYLES["bold"], "color": "&H005AD6FF", "secondary": "&H00FFFFFF"},
    "orange": {**STYLES["bold"], "color": "&H00469CFF", "secondary": "&H00FFFFFF"},
    "mint": {**STYLES["minimal"], "color": "&H00CFFFA7", "secondary": "&H00FFFFFF"},
    "ice": {**STYLES["bold"], "color": "&H00FFDF8D", "secondary": "&H00FFFFFF"},
    "pink": {**STYLES["bold"], "color": "&H00D69FFF", "secondary": "&H00FFFFFF"},
    "red": {**STYLES["bold"], "color": "&H00635EFF", "secondary": "&H00FFFFFF"},
    "purple": {**STYLES["bold"], "color": "&H00FFA0C4", "secondary": "&H00FFFFFF"},
    "outline": {**STYLES["bold"], "color": "&H00FFFFFF", "secondary": "&H00FFFFFF", "thickness": 6, "shadow": 1},
    "news": {**STYLES["boxed"], "color": "&H00FFFFFF", "secondary": "&H00FFFFFF", "factor": .055},
    "poster": {**STYLES["bold"], "color": "&H00C8F0FF", "secondary": "&H00FFFFFF", "factor": .090},
    "serif": {**STYLES["cinema"], "color": "&H00DFF4FF", "secondary": "&H00FFFFFF", "font": "Georgia"},
    "comic": {**STYLES["bold"], "color": "&H006EF2FF", "secondary": "&H00FFFFFF", "thickness": 5},
    "pop": {**STYLES["bold"], "color": "&H00FFFFFF", "secondary": "&H00FFFFFF", "pop": True},
    "karaoke_orange": {**STYLES["karaoke"], "color": "&H00469CFF", "secondary": "&H00FFFFFF", "karaoke": True},
    "karaoke_mint": {**STYLES["karaoke"], "color": "&H00C0FF8D", "secondary": "&H00FFFFFF", "karaoke": True},
    "karaoke_blue": {**STYLES["karaoke"], "color": "&H00FFCC77", "secondary": "&H00FFFFFF", "karaoke": True},
    "karaoke_pink": {**STYLES["karaoke"], "color": "&H00CF91FF", "secondary": "&H00FFFFFF", "karaoke": True},
    "karaoke_red": {**STYLES["karaoke"], "color": "&H006868FF", "secondary": "&H00FFFFFF", "karaoke": True},
})


def validate(style: str, position: int = 78) -> tuple[str, int]:
    style = str(style or "bold").lower()
    if style not in STYLES:
        raise ValueError("Неизвестный шаблон субтитров.")
    try:
        position = int(position)
    except (ValueError, TypeError):
        raise ValueError("Положение субтитров должно быть числом.") from None
    if not 10 <= position <= 95:
        raise ValueError("Положение субтитров должно быть от 10 до 95%.")
    return style, position


def stamp(t: float) -> str:
    # Round to integer centiseconds first; floating-point truncation
    # incorrectly turns 1.20 into 1.19 in some ASR timestamp combinations.
    cs = max(0, int(round(float(t) * 100)))
    hours, remainder = divmod(cs, 360000)
    minutes, remainder = divmod(remainder, 6000)
    seconds, centis = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def clean_text(s: str) -> str:
    return (str(s or "").replace("\\", "").replace("{", "")
            .replace("}", "").replace("\n", " ").replace("\r", " ")
            .strip())



def caption_size(value: int) -> int:
    try:
        size = int(value)
    except (ValueError, TypeError) as exc:
        raise ValueError("Размер субтитров должен быть от 30 до 180%.") from exc
    if not 30 <= size <= 180:
        raise ValueError("Размер субтитров должен быть от 30 до 180%.")
    return size


def caption_letter_case(value: str) -> str:
    case = str(value or "source").lower()
    if case not in ("source", "lower", "upper"):
        raise ValueError("Регистр субтитров должен быть source/lower/upper.")
    return case


def apply_caption_case(value: str, case: str, default_upper: bool = False) -> str:
    if case == "lower":
        return value.lower()
    if case == "upper" or (case == "source" and default_upper):
        return value.upper()
    return value


def caption_words_count(value: int) -> int:
    """Validate visible words per cue; output 1..8 actual recognized words."""
    try:
        count = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("Количество слов должно быть числом от 1 до 8.") from exc
    if count not in range(1, 9):
        raise ValueError("Выбери от 1 до 8 слов в субтитрах.")
    return count


# Match whole Russian words by explicit obscene roots, not arbitrary
# substrings: "страхуй", "хлеб", "рубля", "употреблять" must stay intact.
_OBSCENE = re.compile(
    r"(?:(?:бля(?:д[ьи]|дск|дств|т[ьи]|ха|ть)?|бляд[а-яё]*|блять)"
    r"|(?:(?:на|по|за|до|про|пере|вы|с|от|под|при|раз|об|о|ни|не|у|в)?"
    r"ху(?:й|я|е|ё|и|ю|л[ие]|йн)[а-яё]*)"
    r"|(?:(?:на|по|за|до|про|пере|вы|с|от|под|при|раз|об|о|у|в|не)?"
    r"п[ие]зд[а-яё]*)"
    r"|(?:(?:на|по|за|до|про|пере|вы|с|от|под|при|раз|об|о|у|в|не)?"
    r"(?:[её]б(?:а[тлн]|у[тч]|ё[тш]|е[тш]|н[уыа]|л[аои]|уч|ыр|ан|ош)[а-яё]*|[её]б[а-яё]{0,2}|[её]бан[а-яё]*))"
    r"|(?:муда[кч][а-яё]*|мудил[а-яё]*|гандон[а-яё]*|долбо[её]б[а-яё]*"
    r"|су(?:ка|ки|ку|кой|чка|чки|чек)|пид(?:ор|ар|ер|орас)[а-яё]*))",
    re.IGNORECASE,
)
_WORD = re.compile(r"[а-яё]+", re.IGNORECASE)


def censor_text(text: str) -> str:
    def mask(match):
        word=match.group(0)
        if not _OBSCENE.fullmatch(word):
            return word
        # Always preserve the initial and final letters. Mask only 1–2
        # internal letters; punctuation removal has already happened.
        count=min(2,max(1,len(word)-2))
        first=2 if len(word)>=5 else 1
        return word[:first]+"*#"[:count]+word[first+count:]
    return _WORD.sub(mask,text)


def caption_text(value: str, remove_punctuation: bool = False,
                 censor_profanity: bool = False) -> str:
    """Sanitize ASS markup and optionally remove punctuation from speech.

    Preserve lexical hyphens/apostrophes inside words such as «кто-то»,
    remove external periods, commas, quotes, emojis' punctuation etc.
    """
    text = clean_text(value)
    if not remove_punctuation:
        return censor_text(text) if censor_profanity else text
    result = []
    for i, char in enumerate(text):
        if not unicodedata.category(char).startswith("P"):
            result.append(char)
            continue
        if char in ("-", "‐", "‑", "'", "’") and i and i + 1 < len(text):
            if text[i - 1].isalnum() and text[i + 1].isalnum():
                result.append(char)
    text = "".join(result).strip()
    return censor_text(text) if censor_profanity else text


def _group_words(segments, word_limit: int) -> list[tuple[str, object]]:
    """Merge consecutive word-timed chunks independently from Whisper segments.

    Cloud responses currently arrive in 3-word segments, so grouping only
    inside each segment breaks selections of 4–8 words. Use the flattened
    original word timeline, but split at significant speech pauses (0.9s)
    and avoid displaying a cue for longer than ~4 seconds.
    """
    timeline = []
    buffer = []
    previous_end = None

    def flush():
        nonlocal buffer, previous_end
        if buffer:
            timeline.append(("words", buffer))
        buffer = []
        previous_end = None

    for segment in segments:
        recognized = list(getattr(segment, "words", None) or [])
        if not recognized:
            flush()
            timeline.append(("plain", segment))
            continue
        for word in recognized:
            text = clean_text(getattr(word, "word", ""))
            if not text:
                continue
            try:
                start = float(word.start)
                end = float(word.end)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(start) or not math.isfinite(end) or end <= start:
                continue
            if buffer and (
                len(buffer) >= word_limit
                or (previous_end is not None and start - previous_end >= 0.9)
                or end - float(buffer[0].start) > 4.0
            ):
                flush()
            buffer.append(word)
            previous_end = end
    flush()
    return timeline


def subtitle_ass(
    segments, width: int, height: int, style: str = "bold", position: int = 78,
    offset: float = 0.0, words_per_caption: int = 3,
    remove_punctuation: bool = False,
    size_percent: int = 100, letter_case: str = "source",
    font_family: str = "",
    censor_profanity: bool = False,
) -> tuple[str, int]:
    """Create ASS cues with configurable words, no invented word timestamps."""
    style, position = validate(style, position)
    words_per_caption = caption_words_count(words_per_caption)
    size_percent = caption_size(size_percent)
    letter_case = caption_letter_case(letter_case)
    offset = float(offset)
    if not math.isfinite(offset) or abs(offset) > 5:
        raise ValueError("Сдвиг субтитров должен быть от -5 до +5 секунд.")
    if not isinstance(censor_profanity, bool):
        raise ValueError("Настройка цензуры должна быть true/false.")
    if not isinstance(remove_punctuation, bool):
        raise ValueError("Настройка пунктуации должна быть true/false.")
    data = dict(STYLES[style])
    if font_family:
        if any(ch in font_family for ch in ",\r\n{}\\") or len(font_family) > 100:
            raise ValueError("Некорректное имя шрифта.")
        data["font"] = font_family
    font_size = max(8, round(width * data["factor"] * size_percent / 100))
    margin_v = max(1, round(height * (100 - position) / 100))
    margin_x = max(18, round(width * .04))
    events = []

    for kind, payload in _group_words(segments, words_per_caption):
        if kind == "words":
            group = payload
            parts = [apply_caption_case(
                caption_text(getattr(word, "word", ""), remove_punctuation, censor_profanity),
                letter_case, data["uppercase"],
            ) for word in group]
            nonempty = [(word, part) for word, part in zip(group, parts) if part]
            if not nonempty:
                continue
            begin = max(0.0, float(nonempty[0][0].start) + offset)
            end = max(begin + 0.04, float(nonempty[-1][0].end) + offset)
            if style == "karaoke" or data.get("karaoke"):
                chunks = []
                previous = begin
                for word, word_text in nonempty:
                    # Highlight the exact original word's timestamp.
                    stop = max(previous + 0.03, float(word.end) + offset)
                    dur = max(1, int(round((stop - previous) * 100)))
                    chunks.append(r"{\kf" + str(dur) + "}" + word_text)
                    previous = stop
                value = " ".join(chunks)
            else:
                value = " ".join(part for _, part in nonempty)
                value = (r"{\fscx86\fscy86\t(0,120,\fscx100\fscy100)\fad(25,70)}"
                         if data.get("pop") else r"{\fad(50,80)}") + value
        else:
            segment = payload
            value = apply_caption_case(
                caption_text(getattr(segment, "text", ""), remove_punctuation, censor_profanity),
                letter_case, data["uppercase"],
            )
            if not value:
                continue
            begin = max(0.0, float(segment.start) + offset)
            end = max(begin + 0.04, float(segment.end) + offset)
        events.append(
            f"Dialogue: 0,{stamp(begin)},{stamp(end)},Default,,0,0,0,,{value}"
        )
    fmt = (
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
        "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
        "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
        "MarginL, MarginR, MarginV, Encoding\n"
    )
    header = (
        f"[Script Info]\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\n"
        f"ScaledBorderAndShadow: yes\nWrapStyle: 2\n"
        "\n[V4+ Styles]\n" + fmt
        + "Style: Default,"
        + ",".join([
            data["font"], str(font_size), data["color"], data["secondary"],
            data["outline"], "&H88000000", str(data["bold"]), "0", "0", "0",
            "100", "100", "0", "0", str(data["border"]),
            str(max(1, round(data["thickness"] * size_percent / 100))),
            str(max(0, round(data["shadow"] * size_percent / 100))), "2",
            str(margin_x), str(margin_x), str(margin_v), "1",
        ])
        + "\n\n[Events]\n"
        + "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    return header + "\n".join(events) + "\n", len(events)


def save_ass(
    segments, path: Path, width: int, height: int, style: str,
    position: int, offset: float = 0.0, words_per_caption: int = 3,
    remove_punctuation: bool = False,
    size_percent: int = 100, letter_case: str = "source",
    font_family: str = "",
    censor_profanity: bool = False,
) -> int:
    content, count = subtitle_ass(
        segments, width, height, style, position, offset,
        words_per_caption, remove_punctuation,
        size_percent, letter_case, font_family, censor_profanity,
    )
    Path(path).write_text(content, encoding="utf-8")
    return count


def append_title(ass_path: Path, width: int, height: int, duration: float,
                 job: dict, font_family: str = "") -> bool:
    """Independent static overlay, sharing the existing final libass pass."""
    if job.get("title_enabled") is not True:
        return False
    raw=str(job.get("title_text") or "")[:300]
    lines=[clean_text(line) for line in raw.splitlines()[:6]]
    if not any(lines):
        return False
    style=str(job.get("title_style") or "bold")
    if style not in STYLES:
        raise ValueError("Неизвестный шаблон верхнего текста.")
    size=caption_size(job.get("title_size",80))
    case=caption_letter_case(job.get("title_case","source"))
    x=float(job.get("title_x",50))
    y=float(job.get("title_y",15))
    if not all(math.isfinite(v) and 5<=v<=95 for v in (x,y)):
        raise ValueError("Положение текста должно быть от 5 до 95%.")
    if not math.isfinite(duration) or duration<=0:
        raise ValueError("Неверная длительность верхнего текста.")
    mode=job.get("title_time_mode","full")
    if mode not in ("full","interval"):
        raise ValueError("Неизвестный режим времени текста.")
    begin,stop=0.,duration
    if mode=="interval":
        begin=float(job.get("title_start",0))
        stop=float(job.get("title_end",5))
        if not all(math.isfinite(v) for v in (begin,stop)) or begin<0 or stop<=begin:
            raise ValueError("Укажи правильное время показа верхнего текста.")
        stop=min(stop,duration)
        if stop-begin<.04:
            raise ValueError("Интервал верхнего текста вне выбранного клипа.")
    effect=job.get("title_effect","none")
    if effect not in ("none","fade","pop","slide_up","slide_down","slide_left","slide_right"):
        raise ValueError("Неизвестный эффект верхнего текста.")
    seconds=float(job.get("title_effect_seconds",.5))
    if not math.isfinite(seconds) or not .1<=seconds<=2:
        raise ValueError("Длительность эффекта должна быть от 0.1 до 2 секунд.")
    ms=max(1,round(min(seconds,stop-begin)*1000))
    content,_=subtitle_ass([],width,height,style,78,size_percent=size,
                           letter_case=case,font_family=font_family)
    style_line=next(line for line in content.splitlines() if line.startswith("Style: Default,"))
    # Align to the centre of the text block; the browser uses the same anchor.
    fields=style_line.split(",")
    fields[0]="Style: TopTitle"
    fields[18]="5"
    fields[21]="0"
    title_style=",".join(fields)
    if ass_path.is_file():
        existing=ass_path.read_text(encoding="utf-8")
    else:
        existing,_=subtitle_ass([],width,height)
    existing=existing.replace("\n[Events]\n","\n"+title_style+"\n\n[Events]\n",1)
    value=r"\N".join(apply_caption_case(line,case,STYLES[style]["uppercase"]) for line in lines)
    px,py=round(width*x/100),round(height*y/100)
    tags=r"\an5\q2"
    if effect.startswith("slide_"):
        dx,dy={"slide_up":(0,round(height*.08)),
               "slide_down":(0,-round(height*.08)),
               "slide_left":(round(width*.12),0),
               "slide_right":(-round(width*.12),0)}[effect]
        tags+=rf"\move({px+dx},{py+dy},{px},{py},0,{ms})"
    else:
        tags+=rf"\pos({px},{py})"
    if effect=="fade":
        tags+=rf"\fad({ms},0)"
    elif effect=="pop":
        tags+=rf"\fscx65\fscy65\t(0,{ms},\fscx100\fscy100)"
    event=f"Dialogue: 1,{stamp(begin)},{stamp(stop)},TopTitle,,0,0,0,,{{{tags}}}{value}"
    ass_path.write_text(existing.rstrip()+"\n"+event+"\n",encoding="utf-8")
    return True
