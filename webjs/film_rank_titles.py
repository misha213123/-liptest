"""Single-word labels for TOP Studio, independent of subtitle rendering."""
import re

_WORDS = re.compile(r"[A-Za-zА-Яа-яЁё]+(?:-[A-Za-zА-Яа-яЁё]+)*")
_STOP = frozenset("это вот такой такая такое просто очень когда потом который которая вообще конечно момент реплика".split())


def one_word(value, manual=False):
    """Preserve blank slots; choose one salient word from legacy titles."""
    words = _WORDS.findall(str(value or ""))
    if not words:
        return ""
    if manual:
        word = words[0]
    else:
        useful = [w for w in words if w.lower() not in _STOP] or words
        word = max(enumerate(useful), key=lambda pair: (len(pair[1]), pair[0]))[1]
    return (word[:1].upper() + word[1:])[:24].rstrip("-")
