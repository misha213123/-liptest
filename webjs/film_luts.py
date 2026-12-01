"""Pinned third-party SDR creative LUTs; downloaded on demand and validated.
No remote code is executed. Strength mixes the LUT with the identity cube
once, so FFmpeg needs only one lut3d filter instead of two video streams.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "output" / "film_luts"
PACKS = json.loads(r'''{"slay":{"id":"slay","repo":"slaycamera/luts","ref":"a1709044efe115640dde1dee17d4185fc059af0d","license":"CC BY 4.0","author":"slay — https://www.slaycamera.com/","label":"Slay Cinematic","license_sha":"da6ab6cc8f333d7e89a99812866df8f24374d47c"},"striped":{"id":"striped","repo":"stripedpurple/color-grading-luts","ref":"9757e8b5147693cab49c3fd674bf23dbe28d6c8e","license":"MIT","author":"Striped Purple / Nixua","label":"Striped Purple","license_sha":"635ca9f77200bad53e48b97ad717291e241935d4"},"aniflow":{"id":"aniflow","repo":"DailyDana/Aniflow","ref":"cb2c3dc470006363245a146adf65a56a288341fe","license":"MIT","author":"Daily Dana","label":"Aniflow","license_sha":"c3bee4d94a4f06a6fd07d5ef46e432336233beff"}}''')
CATALOG = json.loads(r'''{"slay_3413ae50f42d":{"pack":"slay","title":"slay amber","path":"luts/slay-01-amber.cube","sha":"3413ae50f42db8cd47db069aa074cc9c8f2a2ae0","size":970501,"category":"Cinematic"},"slay_b5b22b8c7022":{"pack":"slay","title":"slay fade","path":"luts/slay-02-fade.cube","sha":"b5b22b8c70226ebfd06ad2b1d5af9a99786ed693","size":970500,"category":"Cinematic"},"slay_d4457d962ec8":{"pack":"slay","title":"slay neon","path":"luts/slay-03-neon.cube","sha":"d4457d962ec8cf6d4f6fe3218f0ed0688fdc9daa","size":970500,"category":"Cinematic"},"slay_546e5b1f19bf":{"pack":"slay","title":"slay film","path":"luts/slay-04-film.cube","sha":"546e5b1f19bf2fbd85b0d782d4f46f3f1fc05008","size":970500,"category":"Cinematic"},"slay_930281ea509e":{"pack":"slay","title":"slay portrait","path":"luts/slay-05-portrait.cube","sha":"930281ea509ead2d67a8a0ebce41bd0c0ab8194e","size":970504,"category":"Cinematic"},"striped_5a6709722990":{"pack":"striped","title":"Amber Haze","path":"Avant Garde/Striped Purple - Amber Haze.cube","sha":"5a6709722990bcd184dc408cf2a4402f35f28f34","size":885033,"category":"Avant Garde"},"striped_31263a97fc9a":{"pack":"striped","title":"Arcade Dayz","path":"Avant Garde/Striped Purple - Arcade Dayz.cube","sha":"31263a97fc9a04f4440f8f293abbef0a07b1d70e","size":884979,"category":"Avant Garde"},"striped_fbf1d102a8a8":{"pack":"striped","title":"Blow Me Down","path":"Avant Garde/Striped Purple - Blow Me Down.cube","sha":"fbf1d102a8a8dceb87bf1aaef5f377d3bdcc7164","size":885002,"category":"Avant Garde"},"striped_8b025c201940":{"pack":"striped","title":"Caramel Plum Cake","path":"Avant Garde/Striped Purple - Caramel Plum Cake.cube","sha":"8b025c201940b9a487fc0cebc5853d6ed93a1682","size":885028,"category":"Avant Garde"},"striped_5f2540e7cd07":{"pack":"striped","title":"Cherry Champagne","path":"Avant Garde/Striped Purple - Cherry Champagne.cube","sha":"5f2540e7cd0720ceb7cd8e74b94f413af3905bbf","size":885026,"category":"Avant Garde"},"striped_2e140b3680f9":{"pack":"striped","title":"Pendleton","path":"Avant Garde/Striped Purple - Pendleton.cube","sha":"2e140b3680f93a528b88b7dd20c3351a8a84d5ea","size":885031,"category":"Avant Garde"},"striped_43c8e20f5aa0":{"pack":"striped","title":"Polaroid Mint Cream","path":"Avant Garde/Striped Purple - Polaroid Mint Cream.cube","sha":"43c8e20f5aa059910ad9af5a0550c9822f1dfe64","size":885051,"category":"Avant Garde"},"striped_6fb33232fc22":{"pack":"striped","title":"Sugar Plums","path":"Avant Garde/Striped Purple - Sugar Plums.cube","sha":"6fb33232fc229f049923791c95754b92329e8667","size":885016,"category":"Avant Garde"},"striped_53bcbd6b9d3e":{"pack":"striped","title":"Turquoise","path":"Avant Garde/Striped Purple - Turquoise.cube","sha":"53bcbd6b9d3e421967f3733c8221f7203febdd77","size":885031,"category":"Avant Garde"},"striped_a73c8e766cfe":{"pack":"striped","title":"Veggie Crisps","path":"Avant Garde/Striped Purple - Veggie Crisps.cube","sha":"a73c8e766cfea93b33aa70368dccee2568b58572","size":885022,"category":"Avant Garde"},"striped_99a18a3ea6a5":{"pack":"striped","title":"Woelfelly Neon","path":"Avant Garde/Striped Purple - Woelfelly Neon.cube","sha":"99a18a3ea6a54d5869498259957eedbefb7c7e65","size":884982,"category":"Avant Garde"},"striped_877798374915":{"pack":"striped","title":"1910s","path":"Cinema Through The Ages/Striped Purple - 1910s.cube","sha":"8777983749154d676ecf4b4861579f7cc0c194e6","size":7078150,"category":"Cinema Through The Ages"},"striped_43e2c4cc4656":{"pack":"striped","title":"1920s","path":"Cinema Through The Ages/Striped Purple - 1920s.cube","sha":"43e2c4cc46568c7577f40effd7495ffcfffb1a31","size":7078150,"category":"Cinema Through The Ages"},"striped_18659dc36dea":{"pack":"striped","title":"1930s","path":"Cinema Through The Ages/Striped Purple - 1930s.cube","sha":"18659dc36deacb04784d9f71b685aae2151096b1","size":7078150,"category":"Cinema Through The Ages"},"striped_f1da17bac431":{"pack":"striped","title":"1940s","path":"Cinema Through The Ages/Striped Purple - 1940s.cube","sha":"f1da17bac43191dae2385f0d4a5cd08bf8b3eeea","size":7078150,"category":"Cinema Through The Ages"},"striped_3c84f72aa052":{"pack":"striped","title":"1950s","path":"Cinema Through The Ages/Striped Purple - 1950s.cube","sha":"3c84f72aa052d6ae53f99a2a3195255adfb7f2a5","size":7078150,"category":"Cinema Through The Ages"},"striped_e5b88e571b40":{"pack":"striped","title":"1960s","path":"Cinema Through The Ages/Striped Purple - 1960s.cube","sha":"e5b88e571b40aaa3855a16675fe4867f8ac1ed8d","size":7078150,"category":"Cinema Through The Ages"},"striped_68831626fd3a":{"pack":"striped","title":"1970s","path":"Cinema Through The Ages/Striped Purple - 1970s.cube","sha":"68831626fd3aad959ea57204dbfdc863cf779f0b","size":7078150,"category":"Cinema Through The Ages"},"striped_aed192a54c04":{"pack":"striped","title":"1980_s","path":"Cinema Through The Ages/Striped Purple - 1980_s.cube","sha":"aed192a54c04ef8864ee2fd9f3605bc3a482d4b3","size":7078151,"category":"Cinema Through The Ages"},"striped_410a32128d1f":{"pack":"striped","title":"Aricha Blend","path":"Drink it in!/Striped Purple - Aricha Blend.cube","sha":"410a32128d1f480a547f07016378e6e9a498ceb5","size":884980,"category":"Drink it in!"},"striped_644cec6ddbb5":{"pack":"striped","title":"Blue Lagoon","path":"Drink it in!/Striped Purple - Blue Lagoon.cube","sha":"644cec6ddbb550785f3857752088f04bb53abb00","size":7078156,"category":"Drink it in!"},"striped_e15e5f740d10":{"pack":"striped","title":"Horchata","path":"Drink it in!/Striped Purple - Horchata.cube","sha":"e15e5f740d104e096c30330da8553636f202a711","size":884976,"category":"Drink it in!"},"striped_97e75c858a19":{"pack":"striped","title":"Vanilla Bean","path":"Drink it in!/Striped Purple - Vanilla Bean.cube","sha":"97e75c858a19f3b8d11299ba478fa4a9ca04630d","size":884980,"category":"Drink it in!"},"striped_ea5c32fc9b10":{"pack":"striped","title":"Infrared 2","path":"Film Simulations/Infrared/Infrared 2.cube","sha":"ea5c32fc9b102fe51eea14cf74ab667b24e56b12","size":7078130,"category":"Film Simulations"},"striped_1c32ace0c10f":{"pack":"striped","title":"Infrared","path":"Film Simulations/Infrared/Striped Purple - Infrared.cube","sha":"1c32ace0c10f11731ccd913c74d2511aed164da3","size":884976,"category":"Film Simulations"},"striped_d6f85113ee95":{"pack":"striped","title":"Lomochrome Purple 2","path":"Film Simulations/Lomography/Lomochrome Purple 2.cube","sha":"d6f85113ee9549a42c3dfc94ea9d7d4ccfba434c","size":7078139,"category":"Film Simulations"},"striped_cff96706f222":{"pack":"striped","title":"Lomochrome Purple 3","path":"Film Simulations/Lomography/Lomochrome Purple 3.cube","sha":"cff96706f2223df9e0013e2835d0305c8dd4757b","size":7078139,"category":"Film Simulations"},"striped_6f486e2a3549":{"pack":"striped","title":"Lomochrome Purple 4","path":"Film Simulations/Lomography/Lomochrome Purple 4.cube","sha":"6f486e2a354999ae31ea2d16a1901ef0b8bf27c1","size":7078139,"category":"Film Simulations"},"striped_a7995c2654a2":{"pack":"striped","title":"Lomochrome Purple 5","path":"Film Simulations/Lomography/Lomochrome Purple 5.cube","sha":"a7995c2654a233d69462167163af7142f3829e99","size":7078139,"category":"Film Simulations"},"striped_b1dfab39b6fc":{"pack":"striped","title":"Lomochrome Purple","path":"Film Simulations/Lomography/Lomochrome Purple.cube","sha":"b1dfab39b6fca8c33e82661e23d3e5cf383d6ae8","size":7078137,"category":"Film Simulations"},"striped_832ba78ca9cc":{"pack":"striped","title":"Grey Matter","path":"MISC/Striped Purple - Grey Matter.cube","sha":"832ba78ca9cc097871c07be884c824bfd6801464","size":884979,"category":"MISC"},"striped_eeb25ba4b040":{"pack":"striped","title":"December Greens","path":"Scenic Moods/Striped Purple - December Greens.cube","sha":"eeb25ba4b040c0171c2d05ba18a888cac7308aa4","size":7078160,"category":"Scenic Moods"},"striped_7dc0b591884e":{"pack":"striped","title":"Emerald Malaise","path":"Scenic Moods/Striped Purple - Emerald Malaise.cube","sha":"7dc0b591884e9ae51d491aea616c4e51aab6ad1f","size":110864,"category":"Scenic Moods"},"striped_391c9dc448db":{"pack":"striped","title":"Irish Uprising","path":"Scenic Moods/Striped Purple - Irish Uprising.cube","sha":"391c9dc448db3bda7c3bddcf3475fd996c57bc3f","size":885041,"category":"Scenic Moods"},"striped_82a104ad5137":{"pack":"striped","title":"Philly Fog","path":"Scenic Moods/Striped Purple - Philly Fog.cube","sha":"82a104ad51374167498018cb0102ff2897e2d12d","size":110859,"category":"Scenic Moods"},"striped_f7ec17ee9924":{"pack":"striped","title":"Sea Turtle","path":"Scenic Moods/Striped Purple - Sea Turtle.cube","sha":"f7ec17ee99247fe9aeec0e778a599e7e2165c98c","size":7078155,"category":"Scenic Moods"},"striped_33633efb5de7":{"pack":"striped","title":"Seagull Cove","path":"Scenic Moods/Striped Purple - Seagull Cove.cube","sha":"33633efb5de73321afa1f3b5cee10d44cae801fe","size":7078157,"category":"Scenic Moods"},"striped_7c2d4a642f27":{"pack":"striped","title":"Snowy Blues","path":"Scenic Moods/Striped Purple - Snowy Blues.cube","sha":"7c2d4a642f27f07164a00234f7447b93edd0add6","size":885018,"category":"Scenic Moods"},"striped_e2858335473d":{"pack":"striped","title":"Spring Water","path":"Scenic Moods/Striped Purple - Spring Water.cube","sha":"e2858335473d8bda6f0520542be1a1c08fa00dcf","size":110861,"category":"Scenic Moods"},"striped_7bfcd9155d7e":{"pack":"striped","title":"Teal Embers","path":"Scenic Moods/Striped Purple - Teal Embers.cube","sha":"7bfcd9155d7e51fb983d2d1809e24042e1a3a354","size":7078156,"category":"Scenic Moods"},"striped_d7c50afa6160":{"pack":"striped","title":"Teal Supreme","path":"Scenic Moods/Striped Purple - Teal Supreme.cube","sha":"d7c50afa61603be5739720a426e48ddc49ee6066","size":884997,"category":"Scenic Moods"},"striped_fd70fbe242c6":{"pack":"striped","title":"Ara","path":"Zoology/Striped Purple - Ara.cube","sha":"fd70fbe242c601b75939f13d3d7b9bbce3abc629","size":7078088,"category":"Zoology"},"striped_ad18554b5725":{"pack":"striped","title":"Boa","path":"Zoology/Striped Purple - Boa.cube","sha":"ad18554b572572a7e41ac7332d3dbd76cac8277b","size":7078088,"category":"Zoology"},"striped_6b7b714a1d66":{"pack":"striped","title":"Dodo","path":"Zoology/Striped Purple - Dodo.cube","sha":"6b7b714a1d66a7664bfda89bfec74b33792fb581","size":7078089,"category":"Zoology"},"striped_7947bd67ebbb":{"pack":"striped","title":"Great Auk","path":"Zoology/Striped Purple - Great Auk.cube","sha":"7947bd67ebbb231833c04c208c7b85bd939ca208","size":7078154,"category":"Zoology"},"striped_a01e74be12d2":{"pack":"striped","title":"Kraken","path":"Zoology/Striped Purple - Kraken.cube","sha":"a01e74be12d283590427ec0124b1020d5fad9a7f","size":7078091,"category":"Zoology"},"striped_6347c60c2973":{"pack":"striped","title":"Lobster","path":"Zoology/Striped Purple - Lobster.cube","sha":"6347c60c29734afbcc0af16e52dd3fe1674a4c48","size":115662,"category":"Zoology"},"striped_6921604862fa":{"pack":"striped","title":"Moa","path":"Zoology/Striped Purple - Moa.cube","sha":"6921604862fa3877c695a7021fe894884c30b65e","size":7078148,"category":"Zoology"},"striped_7cece09e0d01":{"pack":"striped","title":"Tiger","path":"Zoology/Striped Purple - Tiger.cube","sha":"7cece09e0d01bec9170fe76613032da288d8ff05","size":7078090,"category":"Zoology"},"aniflow_anime_boost":{"pack":"aniflow","title":"Anime Boost","path":"luts/anime-boost.cube","sha":"b86b412649ae97e180ccacaa904c1e293ef70e1d","size":754879,"category":"Aniflow"},"aniflow_bleach":{"pack":"aniflow","title":"Bleach","path":"luts/bleach.cube","sha":"1333fd9759c9699e16589f04cf095e4e44458974","size":754844,"category":"Aniflow"},"aniflow_clean_pop":{"pack":"aniflow","title":"Clean Pop","path":"luts/clean-pop.cube","sha":"4b9e2e126938b8bf16bdfbf1d115e6855c10c79f","size":754865,"category":"Aniflow"},"aniflow_cool_night":{"pack":"aniflow","title":"Cool Night","path":"luts/cool-night.cube","sha":"411d7a447779ae1a989db1e9bcdcdf52bb61e166","size":754846,"category":"Aniflow"},"aniflow_crisp":{"pack":"aniflow","title":"Crisp","path":"luts/crisp.cube","sha":"6b5d281ed0c634a502cb0bcf9a53e496b275d9c1","size":754846,"category":"Aniflow"},"aniflow_faded_film":{"pack":"aniflow","title":"Faded Film","path":"luts/faded-film.cube","sha":"dd33e73f559d797667c18b1fedecd50304716193","size":754862,"category":"Aniflow"},"aniflow_mono_neutral":{"pack":"aniflow","title":"Mono Neutral","path":"luts/mono-neutral.cube","sha":"be9a1ad949fea06613f82fdd3a195de2a262af34","size":754836,"category":"Aniflow"},"aniflow_mono_warm":{"pack":"aniflow","title":"Mono Warm","path":"luts/mono-warm.cube","sha":"f72098fb0798426cdb1d817a53928357202cdce7","size":754844,"category":"Aniflow"},"aniflow_print_warm":{"pack":"aniflow","title":"Print Warm","path":"luts/print-warm.cube","sha":"6c738750f83a16388faaede7b05ee0f99a6c7978","size":754867,"category":"Aniflow"},"aniflow_retro_90s":{"pack":"aniflow","title":"Retro 90s","path":"luts/retro-90s.cube","sha":"42bcd5953b4af326ebc59aa35dd765294a41e600","size":754848,"category":"Aniflow"},"aniflow_soft_pastel":{"pack":"aniflow","title":"Soft Pastel","path":"luts/soft-pastel.cube","sha":"856d588a4721f70b1b38bfd0a45ea75eefea60f8","size":754869,"category":"Aniflow"},"aniflow_teal_orange":{"pack":"aniflow","title":"Teal Orange","path":"luts/teal-orange.cube","sha":"34e08e38df2a9512fe1601424c9384ef4415783d","size":754851,"category":"Aniflow"},"aniflow_vivid":{"pack":"aniflow","title":"Vivid","path":"luts/vivid.cube","sha":"62d860dfd761e1da6bf1ce196cad091799663f49","size":754845,"category":"Aniflow"},"aniflow_warm_evening":{"pack":"aniflow","title":"Warm Evening","path":"luts/warm-evening.cube","sha":"615d5124f741e3354613ec83a0acbaac409a328c","size":754839,"category":"Aniflow"}}''')


def blob_sha(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode("ascii") + b"\0" + data).hexdigest()


def atomic_write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        handle.write(data)
        temporary = Path(handle.name)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def verified_file(pack, remote, sha, limit, destination):
    if destination.is_file() and destination.stat().st_size <= limit:
        data = destination.read_bytes()
        if blob_sha(data) == sha:
            return data
    url = ("https://raw.githubusercontent.com/" + pack["repo"] + "/" +
           pack["ref"] + "/" + quote(remote, safe="/"))
    try:
        with urlopen(Request(url, headers={"User-Agent":"AutoClipper"}), timeout=35) as response:
            data = response.read(limit+1)
    except Exception as exc:
        raise RuntimeError("Не удалось скачать LUT с GitHub. Проверь интернет и повтори.") from exc
    if len(data)>limit or blob_sha(data)!=sha:
        raise RuntimeError("LUT: проверка целостности файла не прошла.")
    atomic_write(destination,data)
    return data


def mixed_cube(data, strength, credit=""):
    """Read standard RGB 3D CUBE, red axis fastest. Reject unsupported domains."""
    size = None
    rows = []
    domain = {"DOMAIN_MIN":(0.,0.,0.),"DOMAIN_MAX":(1.,1.,1.)}
    for line in data.decode("utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("TITLE "):
            continue
        tokens = line.split()
        if tokens[0]=="LUT_3D_SIZE":
            if size is not None or len(tokens)!=2:
                raise ValueError("Invalid LUT size header")
            size=int(tokens[1])
            if not 2<=size<=65:
                raise ValueError("Unsupported LUT cube size")
            continue
        if tokens[0] in domain:
            if len(tokens)!=4:
                raise ValueError("Invalid LUT domain")
            domain[tokens[0]]=tuple(map(float,tokens[1:]))
            continue
        if size is None or len(tokens)!=3 or len(rows)>=size**3:
            raise ValueError("Invalid 3D LUT data")
        values=tuple(map(float,tokens))
        if not all(math.isfinite(v) and -16<=v<=16 for v in values):
            raise ValueError("Invalid LUT value")
        rows.append(values)
    if domain["DOMAIN_MIN"]!=(0.,0.,0.) or domain["DOMAIN_MAX"]!=(1.,1.,1.):
        raise ValueError("Unsupported LUT input domain")
    if size is None or len(rows)!=size**3:
        raise ValueError("Incomplete 3D LUT")
    a=strength/100
    output=["# "+credit.replace("\n"," ").replace("\r"," "),
            "# Adaptation: blended with identity at "+str(strength)+" percent",
            "LUT_3D_SIZE "+str(size),"DOMAIN_MIN 0 0 0","DOMAIN_MAX 1 1 1"]
    for i,values in enumerate(rows):
        identity=(i%size/(size-1), (i//size)%size/(size-1), (i//(size*size))/(size-1))
        output.append(" ".join(f"{(1-a)*v0+a*v1:.8f}" for v0,v1 in zip(identity,values)))
    return ("\n".join(output)+"\n").encode("utf-8")


def ensure_lut(key, strength):
    item=CATALOG.get(key)
    if item is None:
        raise ValueError("Неизвестный LUT.")
    pack=PACKS[item["pack"]]
    folder=CACHE/item["pack"]
    verified_file(pack,"LICENSE",pack["license_sha"],100000,folder/"LICENSE")
    raw=verified_file(pack,item["path"],item["sha"],item["size"],folder/(key+"_source.cube"))
    target=folder/(key+"_mix_v1_"+str(strength)+".cube")
    if not target.is_file():
        credit=pack["author"]+" | "+pack["license"]+" | https://github.com/"+pack["repo"]
        atomic_write(target,mixed_cube(raw,strength,credit))
    return target


def filter_path(path):
    # Escape the option-value layer first, then the filtergraph layer.
    value=str(path.resolve()).replace("\\","/")
    value="".join("\\"+c if c in "\\':" else c for c in value)
    return "".join("\\"+c if c in "\\'[],;" else c for c in value)


def lut_filters(job):
    key=str(job.get("lut_id") or "off")
    strength=float(job.get("lut_strength",50))
    if not math.isfinite(strength):
        raise ValueError("Некорректная интенсивность LUT.")
    strength=round(max(0,min(100,strength)))
    if key=="off" or strength==0:
        return []
    target=ensure_lut(key,strength)
    return ["lut3d=file="+filter_path(target)+":interp=tetrahedral","format=yuv420p"]
