"""Pinned, on-demand Cyrillic fonts from the Google Fonts OFL repository.
Files are cached locally, never committed to Auto-Clipper. Validate Git blob
hash and Russian glyph coverage before exposing fonts to browser or libass.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote
from urllib.request import urlopen, Request

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "output" / "film_fonts"
REVISION = "3be84ecb1cb6f259e6766badc72d86fcb28f5232"
FONTS = {
  "Roboto": [
    "ofl/roboto/Roboto[wdth,wght].ttf",
    "5522a368d9072fd88c299916e61fcff369949061"
  ],
  "Roboto Condensed": [
    "ofl/robotocondensed/RobotoCondensed[wght].ttf",
    "221055572bc92e324d26337dee7b43b435e39fc8"
  ],
  "Roboto Mono": [
    "ofl/robotomono/RobotoMono[wght].ttf",
    "f21d1d716bce3cc756bc618d32be71ce6f733f81"
  ],
  "Open Sans": [
    "ofl/opensans/OpenSans[wdth,wght].ttf",
    "9db85693b027f3b05f6d77471d215f20707127c1"
  ],
  "Inter": [
    "ofl/inter/Inter[opsz,wght].ttf",
    "047c92f6e2212473dc436020afed689527076d44"
  ],
  "Montserrat": [
    "ofl/montserrat/Montserrat[wght].ttf",
    "c97aca18592834d8706549c279cb8d5ac5d85f69"
  ],
  "Montserrat Alternates": [
    "ofl/montserratalternates/MontserratAlternates-Regular.ttf",
    "1930e0e078d9071ca74414a19d5da30fe745710f"
  ],
  "Manrope": [
    "ofl/manrope/Manrope[wght].ttf",
    "75274da58537d6123b14f2cd0c355ad4681fc2b3"
  ],
  "Rubik": [
    "ofl/rubik/Rubik[wght].ttf",
    "a59aeb632df494345a542697c357f608875481b0"
  ],
  "Raleway": [
    "ofl/raleway/Raleway[wght].ttf",
    "d81d42f537c7dc1bbde81b54e4c52a92977a8fde"
  ],
  "Nunito": [
    "ofl/nunito/Nunito[wght].ttf",
    "2ec1f4b0676c83ef33049db87b311171699e9192"
  ],
  "Nunito Sans": [
    "ofl/nunitosans/NunitoSans[YTLC,opsz,wdth,wght].ttf",
    "ccc8565733e7d037ede2c9cc971ceb6375e28733"
  ],
  "IBM Plex Sans": [
    "ofl/ibmplexsans/IBMPlexSans[wdth,wght].ttf",
    "30f837e8b02e8ecddce6cbebc425b1f422392515"
  ],
  "IBM Plex Serif": [
    "ofl/ibmplexserif/IBMPlexSerif-Regular.ttf",
    "069d26a6c7951cd60811dcd100bdf2e6f39cfcc4"
  ],
  "IBM Plex Mono": [
    "ofl/ibmplexmono/IBMPlexMono-Regular.ttf",
    "0c9770d5183ba60dc4350d3e011b782a320761ae"
  ],
  "Arimo": [
    "ofl/arimo/Arimo[wght].ttf",
    "428b8cb4539e4910832f64384b53ae73de91e423"
  ],
  "Overpass": [
    "ofl/overpass/Overpass[wght].ttf",
    "8ed0525358af903127bea16a5ce7a0e182daaa39"
  ],
  "Playfair Display": [
    "ofl/playfairdisplay/PlayfairDisplay[wght].ttf",
    "7a09eb71f10622fd083134ac9ed46f59b21bee18"
  ],
  "Merriweather": [
    "ofl/merriweather/Merriweather[opsz,wdth,wght].ttf",
    "cb775b80fa0a6f3b2aea114869a7171695b50a62"
  ],
  "Lora": [
    "ofl/lora/Lora[wght].ttf",
    "ee1914c3746140523de2940d267ec2215bd85d5b"
  ],
  "Jost": [
    "ofl/jost/Jost[wght].ttf",
    "cdf8630280e37a7e8040dd5a32e3c13a9794e6d4"
  ],
  "Cormorant Garamond": [
    "ofl/cormorantgaramond/CormorantGaramond[wght].ttf",
    "d992a83ce525c330fad3a19087746bcb2dc038ee"
  ],
  "Onest": [
    "ofl/onest/Onest[wght].ttf",
    "477cb31027450d80e486a53119641bf87dde3d4c"
  ],
  "Source Sans 3": [
    "ofl/sourcesans3/SourceSans3[wght].ttf",
    "d259aa494fe7117141a2752a998a52c172bbd42b"
  ],
  "Spectral": [
    "ofl/spectral/Spectral-Regular.ttf",
    "25a6c47f8050e4ea3c9713a02a4843a8d6c503d5"
  ],
  "Mulish": [
    "ofl/mulish/Mulish[wght].ttf",
    "b8f8403ac2f9518a363fc9bd340865d0ae095881"
  ],
  "Oswald": [
    "ofl/oswald/Oswald[wght].ttf",
    "d1a3b9cb1325bf20b3a06ef9849d21c411212a3b"
  ],
  "Noto Sans": [
    "ofl/notosans/NotoSans[wdth,wght].ttf",
    "75575046c015ff623a848096a15779867ba71453"
  ],
  "Noto Serif": [
    "ofl/notoserif/NotoSerif[wdth,wght].ttf",
    "7664d59c95d6c589f7b15017a218f7a42b93f86d"
  ],
  "PT Sans": [
    "ofl/ptsans/PT_Sans-Web-Regular.ttf",
    "83a21b724c47127a95e725b5c6bdfa30fcc1a7be"
  ],
  "PT Serif": [
    "ofl/ptserif/PT_Serif-Web-Regular.ttf",
    "5310691a999658437d6db608b9447d606598753e"
  ],
  "Fira Sans": [
    "ofl/firasans/FiraSans-Regular.ttf",
    "7544de9cc8d102e1597dac2fb71951c2019a08cd"
  ],
  "Amatic SC": [
    "ofl/amaticsc/AmaticSC-Regular.ttf",
    "fc4c36261a275277319a548a8f395ccc3b79f004"
  ],
  "Lobster": [
    "ofl/lobster/Lobster-Regular.ttf",
    "f30b6f66cea410dac2227c04daf40e64c6a8ae4f"
  ],
  "Great Vibes": [
    "ofl/greatvibes/GreatVibes-Regular.ttf",
    "a1327ff3b862246f1f253639040edcc473e5f3a9"
  ],
  "Didact Gothic": [
    "ofl/didactgothic/DidactGothic-Regular.ttf",
    "62bdba3d228333644a2d184d9fe95c999bce796b"
  ],
  "Play": [
    "ofl/play/Play-Regular.ttf",
    "caaa68c02e6f84cd444d0fa1d59dabb067ca9d75"
  ],
  "Unbounded": [
    "ofl/unbounded/Unbounded[wght].ttf",
    "e3c064ddfa3acdd3af2e0f06cd2f2288cc4fcae3"
  ],
  "Rubik Mono One": [
    "ofl/rubikmonoone/RubikMonoOne-Regular.ttf",
    "1923947b912685017b6f8ddcca5766f322d89c29"
  ]
}
RUSSIAN = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯабвгдеёжзийклмнопрстуфхцчшщъыьэюя"


def _family(font):
    cmap = font.getBestCmap() or {}
    if any(ord(ch) not in cmap for ch in RUSSIAN):
        raise RuntimeError("Выбранный шрифт не содержит полного русского алфавита.")
    name = font["name"].getBestFamilyName()
    if not name or not re.fullmatch(r"[\w .'-]{1,100}", name):
        raise RuntimeError("Некорректное семейство шрифта.")
    return name


def ensure_font(name, bold=False):
    if name not in FONTS:
        raise ValueError("Неизвестный шрифт субтитров.")
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont
    relative, expected = FONTS[name]
    folder = CACHE / name.lower().replace(" ", "-") / expected[:12]
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / ("700.ttf" if bold else "400.ttf")
    if target.is_file():
        try:
            with TTFont(target) as font:
                return target, _family(font)
        except Exception:
            pass
    raw = folder / "source.ttf"
    data = raw.read_bytes() if raw.is_file() else b""
    def digest(value):
        return hashlib.sha1(b"blob " + str(len(value)).encode("ascii") + b"\0" + value).hexdigest()
    if digest(data) != expected:
        url = "https://raw.githubusercontent.com/google/fonts/" + REVISION + "/" + quote(relative, safe="/")
        with urlopen(Request(url, headers={"User-Agent":"AutoClipper"}), timeout=30) as response:
            data = response.read(8 * 1024 * 1024 + 1)
        if len(data) > 8 * 1024 * 1024 or digest(data) != expected:
            raise RuntimeError("Не удалось проверить целостность шрифта.")
        # Each font is used locally under its upstream license, with notice.
        license_url = url.rsplit("/", 1)[0] + "/OFL.txt"
        with urlopen(Request(license_url, headers={"User-Agent":"AutoClipper"}), timeout=20) as response:
            license_data = response.read(128 * 1024 + 1)
        if len(license_data) > 128 * 1024 or b"SIL OPEN FONT LICENSE" not in license_data.upper():
            raise RuntimeError("Не удалось проверить лицензию шрифта.")
        (folder / "OFL.txt").write_bytes(license_data)
        # Unique temporary paths keep simultaneous preview/render safe.
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as tmp:
            tmp.write(data)
            temp_path = Path(tmp.name)
        try:
            os.replace(temp_path, raw)
        finally:
            temp_path.unlink(missing_ok=True)
    with TTFont(io.BytesIO(data)) as font:
        if "fvar" in font:
            axes = {a.axisTag: a.defaultValue for a in font["fvar"].axes}
            for axis in font["fvar"].axes:
                if axis.axisTag == "wght":
                    axes["wght"] = max(axis.minValue, min(axis.maxValue, 700 if bold else 400))
            instantiateVariableFont(font, axes, inplace=True)
        family = _family(font)
        with tempfile.NamedTemporaryFile(dir=folder, suffix=".ttf", delete=False) as tmp:
            temp_path = Path(tmp.name)
        try:
            font.save(temp_path)
            os.replace(temp_path, target)
        finally:
            temp_path.unlink(missing_ok=True)
    return target, family


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("font name and weight required")
    try:
        file, family = ensure_font(sys.argv[1], sys.argv[2] == "700")
        print(file.resolve(), flush=True)
    except Exception as exc:
        print("Font unavailable: " + str(exc)[:250], file=sys.stderr)
        raise SystemExit(1)
