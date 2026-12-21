#!/usr/bin/env python3
"""
oonoma_foto_batch.py — één vaste oonoma-look voor een hele map foto's.

Leest NEF/RAW (Nikon D850) of TIFF/JPEG/PNG, geeft elke foto dezelfde
warme, verstilde look en exporteert:

  masters/<naam>.tif              16-bit sRGB master, zonder korrel, volle resolutie
  print_<formaat>/<naam>_<f>.jpg  drukklaar voor Prodigi: 300 DPI + 3 mm afloop, sRGB, met korrel
  web/<naam>_web.jpg              webbeeld voor shop en Pinterest
  contactblad.jpg                 alle foto's naast elkaar om de consistentie te keuren
  manifest.json / manifest.csv    EXIF, SHA-256, instellingen en relatieve paden per foto
  log.txt

De look staat in één bestand (oonoma_look.json). Pas je daar iets aan, dan
worden bij de volgende run alle foto's opnieuw bewerkt; ongewijzigde foto's
met ongewijzigde instellingen worden overgeslagen.

Gebruik:
  python oonoma_foto_batch.py --in  D:\\oonoma\\...\\ruw --uit D:\\oonoma\\...\\bewerkt
  python oonoma_foto_batch.py --in ... --uit ... --proef      # snel: halve resolutie, enkel web + contactblad
  python oonoma_foto_batch.py --in ... --uit ... --werkers 2  # parallel (±3 GB RAM per werker bij 45 MP)

Per-foto bijsturing (optioneel) in <in-map>/uitsnede.json:
  {
    "DSC_0012": {"verticaal": -0.4, "belichting_ev": 0.3},
    "DSC_0040": {"horizontaal": 0.5}
  }
  verticaal/horizontaal: -1 (boven/links) .. 0 (midden) .. 1 (onder/rechts)
  belichting_ev: extra handmatige correctie bovenop de automatische belichting
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import logging
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

import numpy as np
from PIL import Image, ImageCms, ImageDraw, ImageOps

try:
    import rawpy
except ImportError:  # RAW is optioneel: zonder rawpy werken TIFF/JPEG nog
    rawpy = None

try:
    import tifffile
except ImportError:
    tifffile = None

try:
    import exifread
except ImportError:
    exifread = None

SCRIPT_VERSIE = "1.0"
RAW_EXT = {".nef", ".nrw", ".dng", ".cr2", ".cr3", ".arw", ".raf", ".orf", ".rw2"}
BEELD_EXT = {".tif", ".tiff", ".jpg", ".jpeg", ".png"}

log = logging.getLogger("oonoma_foto")

# ---------------------------------------------------------------------------
# instellingen
# ---------------------------------------------------------------------------

STANDAARD_LOOK: dict = {
    "naam": "oonoma warm stil",
    "versie": "2026-12-b",
    "belichting": {
        "auto": True,
        "doel_middengrijs": 0.20,   # lineaire luminantie waar het 'gemiddelde' van de foto op uitkomt
        "max_ophelderen_ev": 2.5,   # RAW zonder cameracurve heeft vaak 1,5–2,5 stop nodig
        "max_verdonkeren_ev": 0.33, # lichte beelden (mist, zand, linnen) blijven licht: hooguit 1/3 stop donkerder
        "hooglicht_ruimte_ev": 1.0, # lucht mag zoveel stops in de zachte schouder lopen (zacht, licht, niet uitgebrand)
        "zwartpunt_percentiel": 0.5,# donkerste 0,5% wordt zwart vóór de matte laag: haalt de waas van grijze dagen weg
        "zwartpunt_sterkte": 1.0,   # 0 = uit
        "zwartpunt_max": 0.04,      # nooit meer dan dit (lineair) wegsnijden
    },
    "witbalans": {
        "warmte": 0.04,             # + = warmer (rood op, blauw neer)
        "tint": 0.0,                # + = magenta, - = groen
    },
    "toon": {
        "hooglicht_zachtheid": 0.6, # 0 = hard clippen, 1 = heel zachte schouder
        "contrast": 0.18,           # S-curve 0..1
        "middentonen_licht": 0.12,  # tilt de middentonen op: luchtig, high-key (0 = uit)
        "zwart_optillen": 0.035,    # mat, nooit diepzwart
        "wit_plafond": 0.02,        # nooit spierwit
    },
    "kleur": {
        "verzadiging": 0.92,        # 1 = ongewijzigd
        "blauw_ontzadigen": 0.55,   # extra ontzadiging van blauw/cyaan (strikt warm-neutraal)
        "blauw_naar_warm": 0.15,    # duwt blauwe tinten richting warm grijs
    },
    "splittoning": {
        "schaduw_kleur": [184, 111, 73],      # terracotta #b86f49
        "schaduw_sterkte": 0.06,
        "hooglicht_kleur": [245, 240, 232],   # kalk/linnen #F5F0E8
        "hooglicht_sterkte": 0.05,
    },
    "lut": {"bestand": None, "sterkte": 1.0},          # optionele .cube (bv. uit Darktable/Resolve)
    "referentie": {"bestand": None, "sterkte": 0.5},   # optioneel: kleuren afstemmen op één afgewerkte foto
    "korrel": {"sterkte": 0.012, "grootte": 1.3, "web_factor": 0.6},
    "export": {
        "dpi": 300,
        "afloop_mm": 3,
        "formaten": [
            {"naam": "30x40", "breedte_cm": 30, "hoogte_cm": 40},
            {"naam": "40x50", "breedte_cm": 40, "hoogte_cm": 50},
        ],
        "jpeg_kwaliteit": 95,
        "web_lange_zijde": 2000,
        "master_tiff": True,
        "artiest": "oonoma",
        "copyright": "© oonoma",
    },
}


def diep_samenvoegen(basis: dict, extra: dict) -> dict:
    uit = copy.deepcopy(basis)
    for k, v in extra.items():
        if isinstance(v, dict) and isinstance(uit.get(k), dict):
            uit[k] = diep_samenvoegen(uit[k], v)
        else:
            uit[k] = v
    return uit


def laad_look(pad: Path | None) -> dict:
    look = copy.deepcopy(STANDAARD_LOOK)
    if pad and pad.exists():
        with open(pad, encoding="utf-8") as f:
            look = diep_samenvoegen(look, json.load(f))
        look["_bron"] = str(pad)
    for sleutel in ("lut", "referentie"):
        bestand = look[sleutel].get("bestand")
        if bestand and pad and not Path(bestand).is_absolute():
            look[sleutel]["bestand"] = str((pad.parent / bestand).resolve())
    return look


def look_hash(look: dict) -> str:
    schoon = {k: v for k, v in look.items() if not k.startswith("_")}
    tekst = json.dumps(schoon, sort_keys=True, ensure_ascii=False) + SCRIPT_VERSIE
    return hashlib.sha256(tekst.encode("utf-8")).hexdigest()[:16]


def sha256_bestand(pad: Path) -> str:
    h = hashlib.sha256()
    with open(pad, "rb") as f:
        for blok in iter(lambda: f.read(1 << 20), b""):
            h.update(blok)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# kleurruimte
# ---------------------------------------------------------------------------

def srgb_naar_lineair(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4).astype(np.float32)


def lineair_naar_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1 / 2.4) - 0.055).astype(np.float32)


_M_LMS = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                   [0.2119034982, 0.6806995451, 0.1073969566],
                   [0.0883024619, 0.2817188376, 0.6299787005]], dtype=np.float32)
_M_LAB = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
                   [1.9779984951, -2.4285922050, 0.4505937099],
                   [0.0259040371, 0.7827717662, -0.8086757660]], dtype=np.float32)
_M_LAB_INV = np.linalg.inv(_M_LAB).astype(np.float32)
_M_LMS_INV = np.linalg.inv(_M_LMS).astype(np.float32)


def lineair_naar_oklab(rgb: np.ndarray) -> np.ndarray:
    return np.cbrt(rgb @ _M_LMS.T) @ _M_LAB.T


def oklab_naar_lineair(lab: np.ndarray) -> np.ndarray:
    lms = lab @ _M_LAB_INV.T
    return (lms * lms * lms) @ _M_LMS_INV.T


def luma(rgb: np.ndarray) -> np.ndarray:
    return rgb[..., 0] * 0.2126 + rgb[..., 1] * 0.7152 + rgb[..., 2] * 0.0722


# ---------------------------------------------------------------------------
# inlezen
# ---------------------------------------------------------------------------

def lees_beeld(pad: Path, halve_resolutie: bool = False) -> np.ndarray:
    """Geeft lineaire sRGB-primaries als float32 (H, W, 3), wit = 1.0."""
    ext = pad.suffix.lower()
    if ext in RAW_EXT:
        if rawpy is None:
            raise RuntimeError("rawpy is niet geïnstalleerd (pip install rawpy) — of zet de NEF eerst om naar 16-bit TIFF")
        with rawpy.imread(str(pad)) as raw:
            rgb16 = raw.postprocess(
                use_camera_wb=True,
                no_auto_bright=True,
                output_bps=16,
                gamma=(1, 1),
                output_color=rawpy.ColorSpace.sRGB,
                half_size=halve_resolutie,
                highlight_mode=rawpy.HighlightMode.Blend,
            )
        return rgb16.astype(np.float32) / 65535.0

    if ext in {".tif", ".tiff"} and tifffile is not None:
        data = tifffile.imread(str(pad))
        if data.ndim == 2:
            data = np.stack([data] * 3, axis=-1)
        data = data[..., :3]
        schaal = 65535.0 if data.dtype == np.uint16 else 255.0 if data.dtype == np.uint8 else 1.0
        rgb = data.astype(np.float32) / schaal
    else:
        with Image.open(pad) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            rgb = np.asarray(im, dtype=np.float32) / 255.0
    if halve_resolutie:
        rgb = rgb[::2, ::2]
    return srgb_naar_lineair(rgb)


def lees_exif(pad: Path) -> dict:
    if exifread is None:
        return {}
    velden = {
        "datum": "EXIF DateTimeOriginal",
        "camera": "Image Model",
        "lens": "EXIF LensModel",
        "brandpuntsafstand": "EXIF FocalLength",
        "diafragma": "EXIF FNumber",
        "sluitertijd": "EXIF ExposureTime",
        "iso": "EXIF ISOSpeedRatings",
    }
    try:
        with open(pad, "rb") as f:
            tags = exifread.process_file(f, details=False)
    except Exception as fout:  # EXIF mag nooit de verwerking breken
        log.warning("EXIF niet leesbaar voor %s: %s", pad.name, fout)
        return {}
    uit = {}
    for naam, tag in velden.items():
        if tag in tags:
            waarde = str(tags[tag])
            if naam == "diafragma" and "/" in waarde:
                t, n = waarde.split("/")
                waarde = f"{float(t) / float(n):.1f}"
            uit[naam] = waarde
    return uit


# ---------------------------------------------------------------------------
# de look
# ---------------------------------------------------------------------------

def belichting_normaliseren(rgb: np.ndarray, cfg: dict, extra_ev: float) -> tuple[np.ndarray, dict]:
    """Zwartpunt + belichting in lineair licht.

    De belichting mikt op een vast middengrijs, maar mag de lichtste 0,5% (meestal de lucht)
    niet verder duwen dan `hooglicht_ruimte_ev` stops in de zachte schouder.
    """
    zwart, ev = 0.0, 0.0
    if cfg["auto"]:
        y = luma(rgb[::8, ::8])
        if cfg.get("zwartpunt_sterkte", 0):
            zwart = float(np.percentile(y, cfg["zwartpunt_percentiel"])) * cfg["zwartpunt_sterkte"]
            zwart = min(max(zwart, 0.0), cfg["zwartpunt_max"])
            y = np.clip((y - zwart) / (1 - zwart), 0, None)
        geldig = y[(y > 1e-4) & (y < 0.98)]
        if geldig.size:
            sleutel = float(np.exp(np.mean(np.log(geldig))))
            ev = math.log2(cfg["doel_middengrijs"] / max(sleutel, 1e-6))
            if ev > 0:
                hoog = float(np.percentile(y, 99.5))
                plafond = math.log2((2.0 ** cfg.get("hooglicht_ruimte_ev", 1.0)) / max(hoog, 1e-6))
                ev = min(ev, max(plafond, 0.0))
            ev = max(-cfg["max_verdonkeren_ev"], min(cfg["max_ophelderen_ev"], ev))
    if zwart:
        rgb -= np.float32(zwart)
        rgb *= np.float32(1 / (1 - zwart))
        np.clip(rgb, 0, None, out=rgb)
    ev += extra_ev
    if ev:
        rgb *= np.float32(2.0 ** ev)
    return rgb, {"belichting_ev": round(ev, 3), "zwartpunt": round(zwart, 4)}


def witbalans(rgb: np.ndarray, cfg: dict) -> np.ndarray:
    w, t = cfg["warmte"], cfg["tint"]
    rgb *= np.array([1 + w, 1 - t, 1 - w], dtype=np.float32)
    return rgb


def hooglicht_schouder(rgb: np.ndarray, zachtheid: float) -> np.ndarray:
    if zachtheid <= 0:
        return np.clip(rgb, 0, 1, out=rgb)
    knie = np.float32(1.0 - 0.5 * zachtheid)
    rest = np.float32(1.0) - knie
    boven = rgb > knie
    rgb[boven] = knie + rest * (1.0 - np.exp(-(rgb[boven] - knie) / rest))
    np.clip(rgb, 0, 1, out=rgb)
    return rgb


def toon(rgb: np.ndarray, cfg: dict) -> np.ndarray:
    licht = cfg.get("middentonen_licht", 0)
    if licht:
        np.power(np.clip(rgb, 0, 1, out=rgb), np.float32(1 / (1 + licht)), out=rgb)
    c = np.float32(cfg["contrast"])
    if c:
        s = rgb * rgb * (3 - 2 * rgb)
        rgb += c * (s - rgb)
    zl, wp = np.float32(cfg["zwart_optillen"]), np.float32(cfg["wit_plafond"])
    rgb *= (1 - zl - wp)
    rgb += zl
    return rgb


def kleur(rgb: np.ndarray, cfg: dict) -> np.ndarray:
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    y = luma(rgb)
    blauw = np.clip((b - (r + g) * 0.5) * 4.0, 0, 1)
    cyaan = np.clip((np.minimum(g, b) - r) * 4.0, 0, 1)
    w = np.maximum(blauw, cyaan)
    factor = np.float32(cfg["verzadiging"]) * (1 - np.float32(cfg["blauw_ontzadigen"]) * w)
    rgb -= y[..., None]
    rgb *= factor[..., None]
    rgb += y[..., None]
    if cfg["blauw_naar_warm"]:
        verschuiving = w * np.float32(cfg["blauw_naar_warm"]) * np.clip(rgb[..., 2] - y, 0, None)
        rgb += verschuiving[..., None] * np.array([0.6, 0.2, -1.0], dtype=np.float32)
    return rgb


def splittoning(rgb: np.ndarray, cfg: dict) -> np.ndarray:
    y = np.clip(luma(rgb), 0, 1)
    for kleur_sleutel, sterkte_sleutel, gewicht in (
        ("schaduw_kleur", "schaduw_sterkte", (1 - y) ** 2),
        ("hooglicht_kleur", "hooglicht_sterkte", y ** 2),
    ):
        sterkte = cfg[sterkte_sleutel]
        if not sterkte:
            continue
        k = np.array(cfg[kleur_sleutel], dtype=np.float32) / 255.0
        richting = k - k.mean()
        rgb += (gewicht * np.float32(sterkte))[..., None] * richting
    return rgb


def lees_cube(pad: Path) -> np.ndarray:
    n, rijen, dmin, dmax = None, [], np.zeros(3, np.float32), np.ones(3, np.float32)
    with open(pad, encoding="utf-8", errors="ignore") as f:
        for regel in f:
            regel = regel.strip()
            if not regel or regel.startswith("#") or regel.startswith("TITLE"):
                continue
            delen = regel.split()
            if delen[0] == "LUT_3D_SIZE":
                n = int(delen[1])
            elif delen[0] == "DOMAIN_MIN":
                dmin = np.array(delen[1:4], np.float32)
            elif delen[0] == "DOMAIN_MAX":
                dmax = np.array(delen[1:4], np.float32)
            elif delen[0][0].isdigit() or delen[0][0] in "-.":
                rijen.append([float(v) for v in delen[:3]])
    if not n or len(rijen) != n ** 3:
        raise ValueError(f"ongeldige .cube: {pad}")
    tabel = np.array(rijen, np.float32).reshape(n, n, n, 3)  # [b][g][r], rood varieert het snelst
    return tabel, dmin, dmax


def pas_lut_toe(rgb: np.ndarray, lut, sterkte: float, blok: int = 256) -> np.ndarray:
    tabel, dmin, dmax = lut
    n = tabel.shape[0]
    for start in range(0, rgb.shape[0], blok):
        stuk = rgb[start:start + blok]
        x = np.clip((stuk - dmin) / (dmax - dmin), 0, 1) * (n - 1)
        i0 = np.minimum(x.astype(np.int32), n - 2)
        f = x - i0
        ri, gi, bi = i0[..., 0], i0[..., 1], i0[..., 2]
        fr, fg, fb = f[..., 0:1], f[..., 1:2], f[..., 2:3]
        uit = np.zeros_like(stuk)
        for db in (0, 1):
            wb = fb if db else 1 - fb
            for dg in (0, 1):
                wg = fg if dg else 1 - fg
                for dr in (0, 1):
                    wr = fr if dr else 1 - fr
                    uit += tabel[bi + db, gi + dg, ri + dr] * (wr * wg * wb)
        rgb[start:start + blok] = stuk + np.float32(sterkte) * (uit - stuk)
    return rgb


def kleurstatistiek(srgb: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    lab = lineair_naar_oklab(srgb_naar_lineair(srgb[::8, ::8]))
    ab = lab[..., 1:].reshape(-1, 2)
    return ab.mean(axis=0), ab.std(axis=0) + 1e-6


def referentie_afstemmen(srgb: np.ndarray, ref_stat, sterkte: float) -> np.ndarray:
    ref_mu, ref_sd = ref_stat
    mu, sd = kleurstatistiek(srgb)
    lab = lineair_naar_oklab(srgb_naar_lineair(srgb))
    doel = (lab[..., 1:] - mu) * (ref_sd / sd) + ref_mu
    lab[..., 1:] += np.float32(sterkte) * (doel - lab[..., 1:])
    return lineair_naar_srgb(oklab_naar_lineair(lab))


def pas_look_toe(lineair: np.ndarray, look: dict, extra_ev: float, lut, ref_stat) -> tuple[np.ndarray, dict]:
    """Lineair in, weergave-sRGB (0..1) uit."""
    rgb, info = belichting_normaliseren(lineair, look["belichting"], extra_ev)
    rgb = witbalans(rgb, look["witbalans"])
    rgb = hooglicht_schouder(rgb, look["toon"]["hooglicht_zachtheid"])
    rgb = lineair_naar_srgb(rgb)
    rgb = toon(rgb, look["toon"])
    rgb = kleur(rgb, look["kleur"])
    rgb = splittoning(rgb, look["splittoning"])
    np.clip(rgb, 0, 1, out=rgb)
    if lut is not None:
        rgb = pas_lut_toe(rgb, lut, look["lut"]["sterkte"])
    if ref_stat is not None and look["referentie"]["sterkte"]:
        rgb = referentie_afstemmen(rgb, ref_stat, look["referentie"]["sterkte"])
    np.clip(rgb, 0, 1, out=rgb)
    return rgb, info


# ---------------------------------------------------------------------------
# uitsnede, schalen, korrel
# ---------------------------------------------------------------------------

def mm_naar_px(mm: float, dpi: int) -> int:
    return int(round(mm / 25.4 * dpi))


def uitsnijden(rgb: np.ndarray, verhouding: float, verticaal: float, horizontaal: float) -> np.ndarray:
    h, w = rgb.shape[:2]
    if w / h > verhouding:
        nw, nh = int(round(h * verhouding)), h
    else:
        nw, nh = w, int(round(w / verhouding))
    x0 = int(round((w - nw) * (horizontaal + 1) / 2))
    y0 = int(round((h - nh) * (verticaal + 1) / 2))
    return rgb[y0:y0 + nh, x0:x0 + nw]


def schalen(rgb: np.ndarray, breedte: int, hoogte: int) -> np.ndarray:
    if rgb.shape[1] == breedte and rgb.shape[0] == hoogte:
        return rgb.copy()
    kanalen = []
    for c in range(3):
        kanaal = Image.fromarray(np.ascontiguousarray(rgb[..., c]), mode="F")
        kanalen.append(np.array(kanaal.resize((breedte, hoogte), Image.Resampling.LANCZOS), dtype=np.float32))
    return np.clip(np.stack(kanalen, axis=-1), 0, 1)


def korrel(rgb: np.ndarray, sterkte: float, grootte: float, zaad: int) -> np.ndarray:
    if sterkte <= 0:
        return rgb
    h, w = rgb.shape[:2]
    rng = np.random.default_rng(zaad)
    kh, kw = max(1, int(h / grootte)), max(1, int(w / grootte))
    ruis = rng.standard_normal((kh, kw), dtype=np.float32)
    if (kh, kw) != (h, w):
        ruis = np.array(Image.fromarray(ruis, mode="F").resize((w, h), Image.Resampling.BICUBIC), dtype=np.float32)
    ruis /= (ruis.std() + 1e-6)
    y = luma(rgb)
    gewicht = 0.3 + 2.8 * y * (1 - y)  # filmkorrel: het sterkst in de middentonen
    rgb += (ruis * gewicht * np.float32(sterkte))[..., None]
    return np.clip(rgb, 0, 1, out=rgb)


# ---------------------------------------------------------------------------
# wegschrijven
# ---------------------------------------------------------------------------

_SRGB_ICC: bytes | None = None


def srgb_icc() -> bytes:
    global _SRGB_ICC
    if _SRGB_ICC is None:
        _SRGB_ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    return _SRGB_ICC


def maak_exif(meta: dict, look: dict) -> Image.Exif:
    exif = Image.Exif()
    exif[0x013B] = look["export"]["artiest"]
    exif[0x8298] = look["export"]["copyright"]
    exif[0x0131] = f"oonoma_foto_batch {SCRIPT_VERSIE} / look {look['versie']}"
    if meta.get("camera"):
        exif[0x0110] = meta["camera"]
    if meta.get("datum"):
        exif.get_ifd(0x8769)[0x9003] = meta["datum"]
    return exif


def bewaar_jpeg(rgb: np.ndarray, pad: Path, dpi: int, kwaliteit: int, exif: Image.Exif) -> None:
    pad.parent.mkdir(parents=True, exist_ok=True)
    acht_bit = (rgb * 255.0 + 0.5).astype(np.uint8)
    Image.fromarray(acht_bit, "RGB").save(
        pad, "JPEG", quality=kwaliteit, subsampling=0, optimize=True,
        dpi=(dpi, dpi), icc_profile=srgb_icc(), exif=exif.tobytes(),
    )


def bewaar_tiff16(rgb: np.ndarray, pad: Path, dpi: int) -> None:
    pad.parent.mkdir(parents=True, exist_ok=True)
    data = (rgb * 65535.0 + 0.5).astype(np.uint16)
    if tifffile is not None:
        tifffile.imwrite(
            str(pad), data, photometric="rgb", compression="zlib",
            resolution=(dpi, dpi), resolutionunit="INCH",
            extratags=[(34675, 7, None, srgb_icc(), True)],
        )
    else:  # zonder tifffile: 8-bit TIFF als noodoplossing
        Image.fromarray((rgb * 255.0 + 0.5).astype(np.uint8), "RGB").save(
            pad, "TIFF", compression="tiff_deflate", dpi=(dpi, dpi), icc_profile=srgb_icc())


# ---------------------------------------------------------------------------
# één foto
# ---------------------------------------------------------------------------

def verwerk_foto(bron: Path, uit: Path, look: dict, sturing: dict, proef: bool) -> dict:
    t0 = time.time()
    naam = bron.stem
    exp = look["export"]
    dpi = exp["dpi"]
    lut = lees_cube(Path(look["lut"]["bestand"])) if look["lut"].get("bestand") else None
    ref_stat = None
    if look["referentie"].get("bestand"):
        with Image.open(look["referentie"]["bestand"]) as ref:
            ref = ImageOps.exif_transpose(ref).convert("RGB")
            ref.thumbnail((1200, 1200))
            ref_stat = kleurstatistiek(np.asarray(ref, dtype=np.float32) / 255.0)

    meta = lees_exif(bron)
    lineair = lees_beeld(bron, halve_resolutie=proef)
    bron_h, bron_w = lineair.shape[:2]
    srgb, look_info = pas_look_toe(lineair, look, float(sturing.get("belichting_ev", 0.0)), lut, ref_stat)
    del lineair

    staand = srgb.shape[0] >= srgb.shape[1]
    verticaal = float(sturing.get("verticaal", 0.0))
    horizontaal = float(sturing.get("horizontaal", 0.0))
    exif = maak_exif(meta, look)
    zaad = int(hashlib.sha256(naam.encode("utf-8")).hexdigest()[:8], 16)
    uitvoer: list[dict] = []

    def registreer(pad: Path, soort: str, b: int, h: int, opgeschaald: bool = False) -> None:
        uitvoer.append({
            "soort": soort,
            "pad": pad.relative_to(uit).as_posix(),
            "breedte_px": b,
            "hoogte_px": h,
            "opgeschaald": opgeschaald,
            "sha256": sha256_bestand(pad),
        })

    if not proef and exp.get("master_tiff", True):
        pad = uit / "masters" / f"{naam}.tif"
        bewaar_tiff16(srgb, pad, dpi)
        registreer(pad, "master", srgb.shape[1], srgb.shape[0])

    if not proef:
        afloop = exp["afloop_mm"]
        for fmt in exp["formaten"]:
            b_mm = fmt["breedte_cm"] * 10 + 2 * afloop
            h_mm = fmt["hoogte_cm"] * 10 + 2 * afloop
            if not staand:
                b_mm, h_mm = h_mm, b_mm
            b_px, h_px = mm_naar_px(b_mm, dpi), mm_naar_px(h_mm, dpi)
            stuk = uitsnijden(srgb, b_mm / h_mm, verticaal, horizontaal)
            opgeschaald = stuk.shape[1] < b_px or stuk.shape[0] < h_px
            if opgeschaald:
                log.warning("%s: te weinig pixels voor %s (%dx%d nodig, %dx%d beschikbaar) — wordt opgeschaald",
                            naam, fmt["naam"], b_px, h_px, stuk.shape[1], stuk.shape[0])
            beeld = schalen(stuk, b_px, h_px)
            beeld = korrel(beeld, look["korrel"]["sterkte"], look["korrel"]["grootte"], zaad)
            pad = uit / f"print_{fmt['naam']}" / f"{naam}_{fmt['naam']}.jpg"
            bewaar_jpeg(beeld, pad, dpi, exp["jpeg_kwaliteit"], exif)
            registreer(pad, f"print_{fmt['naam']}", b_px, h_px, opgeschaald)
            del beeld

    lang = exp["web_lange_zijde"]
    eerste = exp["formaten"][0]
    verh = (eerste["breedte_cm"] / eerste["hoogte_cm"]) if staand else (eerste["hoogte_cm"] / eerste["breedte_cm"])
    stuk = uitsnijden(srgb, verh, verticaal, horizontaal)
    f = lang / max(stuk.shape[:2])
    wb, wh = max(1, round(stuk.shape[1] * f)), max(1, round(stuk.shape[0] * f))
    web = schalen(stuk, wb, wh)
    web = korrel(web, look["korrel"]["sterkte"] * look["korrel"]["web_factor"], look["korrel"]["grootte"], zaad + 1)
    pad = uit / "web" / f"{naam}_web.jpg"
    bewaar_jpeg(web, pad, 72, 90, exif)
    registreer(pad, "web", wb, wh)

    return {
        "bestand": bron.name,
        "naam": naam,
        "bron_sha256": sha256_bestand(bron),
        "bron_px": [bron_w, bron_h],
        "exif": meta,
        "sturing": sturing,
        **look_info,
        "uitvoer": uitvoer,
        "duur_s": round(time.time() - t0, 1),
    }


def _werker(args):
    bron, uit, look, sturing, proef = args
    try:
        return verwerk_foto(bron, uit, look, sturing, proef), None
    except Exception as fout:
        return None, f"{bron.name}: {type(fout).__name__}: {fout}"


# ---------------------------------------------------------------------------
# contactblad & manifest
# ---------------------------------------------------------------------------

def _lettertype(grootte: int):
    from PIL import ImageFont
    for naam in ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(naam, grootte)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=grootte)
    except TypeError:
        return ImageFont.load_default()


def maak_contactblad(items: list[dict], uit: Path, look: dict) -> Path | None:
    """Overzicht in één blad + genummerde pagina's (20 per pagina) om een selectie te maken."""
    webs = []
    for item in items:
        for u in item["uitvoer"]:
            if u["soort"] == "web" and (uit / u["pad"]).exists():
                webs.append((item["naam"], uit / u["pad"]))
    if not webs:
        return None
    papier = tuple(int(look["export"].get("contactblad_achtergrond", "F5F0E8")[i:i + 2], 16) for i in (0, 2, 4))
    inkt = (43, 41, 39)

    def blad(reeks, start_nr, kolommen, cel, marge, tekst_h, groot):
        rijen = math.ceil(len(reeks) / kolommen)
        b = Image.new("RGB", (kolommen * (cel + marge) + marge, rijen * (cel + marge + tekst_h) + marge), papier)
        teken = ImageDraw.Draw(b)
        f_nr, f_naam = _lettertype(groot), _lettertype(max(12, groot // 2))
        for i, (naam, pad) in enumerate(reeks):
            with Image.open(pad) as im:
                im.thumbnail((cel, cel))
                x0 = marge + (i % kolommen) * (cel + marge)
                y0 = marge + (i // kolommen) * (cel + marge + tekst_h)
                b.paste(im, (x0 + (cel - im.width) // 2, y0 + (cel - im.height)))
            teken.text((x0, y0 + cel + 4), f"{start_nr + i}", fill=inkt, font=f_nr)
            teken.text((x0 + groot * 2.2, y0 + cel + 4 + groot // 3), naam, fill=inkt, font=f_naam)
        return b

    for oud in uit.glob("contactblad_*.jpg"):
        oud.unlink()
    per_pagina = 20
    for p_i in range(0, len(webs), per_pagina):
        pagina = blad(webs[p_i:p_i + per_pagina], p_i + 1, 4, 560, 28, 56, 36)
        pagina.save(uit / f"contactblad_{p_i // per_pagina + 1:02d}.jpg", "JPEG", quality=90)
    pad = uit / "contactblad.jpg"
    blad(webs, 1, 8, 240, 16, 30, 20).save(pad, "JPEG", quality=88)
    return pad


def kopieer_selectie(keuzes: list[str], items: list[dict], uit: Path, doel: Path, met_masters: bool) -> int:
    """Kopieert de gekozen foto's (nummer van het contactblad of bestandsnaam) naar `doel`."""
    import shutil
    namen = [i["naam"] for i in items]
    gekozen, onbekend = [], []
    for k in keuzes:
        for deel in k.replace(",", " ").split():
            if deel.isdigit() and 1 <= int(deel) <= len(items):
                gekozen.append(items[int(deel) - 1])
            elif Path(deel).stem in namen:
                gekozen.append(items[namen.index(Path(deel).stem)])
            else:
                onbekend.append(deel)
    for o in onbekend:
        log.warning("selectie: '%s' niet gevonden", o)
    gezien, lijst = set(), []
    for item in gekozen:
        if item["naam"] in gezien:
            continue
        gezien.add(item["naam"])
        lijst.append(item)
        for u in item["uitvoer"]:
            if u["soort"] == "master" and not met_masters:
                continue
            bron = uit / u["pad"]
            if not bron.exists():
                log.warning("selectie: %s ontbreekt (eerst volledig exporteren, niet enkel --proef)", u["pad"])
                continue
            bestemming = doel / u["pad"]
            bestemming.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(bron, bestemming)
    doel.mkdir(parents=True, exist_ok=True)
    with open(doel / "selectie.txt", "w", encoding="utf-8") as f:
        for item in lijst:
            nr = namen.index(item["naam"]) + 1
            f.write(f"{nr}\t{item['bestand']}\n")
    log.info("selectie: %d foto's gekopieerd naar %s", len(lijst), doel)
    return len(lijst)


def lees_manifest(uit: Path) -> dict:
    pad = uit / "manifest.json"
    if not pad.exists():
        return {}
    with open(pad, encoding="utf-8") as f:
        data = json.load(f)
    return {item["bestand"]: item for item in data.get("fotos", [])}


def schrijf_manifest(uit: Path, items: dict, look: dict, lhash: str) -> None:
    fotos = sorted(items.values(), key=lambda i: i["bestand"])
    data = {
        "script_versie": SCRIPT_VERSIE,
        "look": look.get("naam"),
        "look_versie": look.get("versie"),
        "look_hash": lhash,
        "bijgewerkt": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "fotos": fotos,
    }
    tmp = uit / "manifest.json.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp.replace(uit / "manifest.json")

    with open(uit / "manifest.csv", "w", encoding="utf-8-sig", newline="") as f:
        schrijver = csv.writer(f, delimiter=";")
        schrijver.writerow(["bestand", "datum", "camera", "lens", "brandpuntsafstand", "diafragma",
                            "sluitertijd", "iso", "belichting_ev", "soort", "pad", "breedte_px",
                            "hoogte_px", "opgeschaald", "sha256"])
        for item in fotos:
            e = item.get("exif", {})
            for u in item["uitvoer"]:
                schrijver.writerow([item["bestand"], e.get("datum", ""), e.get("camera", ""), e.get("lens", ""),
                                    e.get("brandpuntsafstand", ""), e.get("diafragma", ""), e.get("sluitertijd", ""),
                                    e.get("iso", ""), item.get("belichting_ev", ""), u["soort"], u["pad"],
                                    u["breedte_px"], u["hoogte_px"], u["opgeschaald"], u["sha256"]])


# ---------------------------------------------------------------------------
# hoofdprogramma
# ---------------------------------------------------------------------------

def zoek_bronnen(map_in: Path, alleen: list[str] | None) -> list[Path]:
    bronnen = sorted(p for p in map_in.iterdir()
                     if p.is_file() and p.suffix.lower() in RAW_EXT | BEELD_EXT and not p.name.startswith("."))
    # een NEF en een JPEG met dezelfde naam (RAW+JPEG): enkel de RAW gebruiken
    raw_namen = {p.stem for p in bronnen if p.suffix.lower() in RAW_EXT}
    bronnen = [p for p in bronnen if p.suffix.lower() in RAW_EXT or p.stem not in raw_namen]
    if alleen:
        bronnen = [p for p in bronnen if p.stem in alleen or p.name in alleen]
    return bronnen


def is_actueel(oud: dict | None, bron: Path, uit: Path, lhash: str, sturing: dict) -> bool:
    if not oud or oud.get("look_hash") != lhash or oud.get("sturing") != sturing:
        return False
    if oud.get("bron_sha256") != sha256_bestand(bron):
        return False
    return all((uit / u["pad"]).exists() for u in oud.get("uitvoer", []))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Geef een map foto's één vaste oonoma-look en exporteer drukklaar.")
    p.add_argument("--in", dest="map_in", required=True, type=Path, help="map met NEF/TIFF/JPEG")
    p.add_argument("--uit", dest="map_uit", required=True, type=Path, help="uitvoermap")
    p.add_argument("--look", type=Path, default=Path(__file__).with_name("oonoma_look.json"),
                   help="look-instellingen (standaard: oonoma_look.json naast dit script)")
    p.add_argument("--proef", action="store_true",
                   help="snel proefdraaien: halve resolutie, enkel web + contactblad, in <uit>\\_proef")
    p.add_argument("--werkers", type=int, default=1, help="aantal foto's tegelijk (RAM!)")
    p.add_argument("--forceer", action="store_true", help="alles opnieuw, ook wat al actueel is")
    p.add_argument("--alleen", nargs="*", help="enkel deze bestandsnamen (zonder of met extensie)")
    p.add_argument("--selectie", nargs="+",
                   help="kopieer deze foto's (nummers van het contactblad of bestandsnamen) naar --selectie-map")
    p.add_argument("--selectie-map", type=Path, help="doelmap voor --selectie")
    p.add_argument("--met-masters", action="store_true", help="kopieer bij --selectie ook de 16-bit masters (±150 MB/foto)")
    args = p.parse_args(argv)

    map_in: Path = args.map_in.resolve()
    uit: Path = args.map_uit.resolve() / ("_proef" if args.proef else "")
    if not map_in.is_dir():
        print(f"Invoermap bestaat niet: {map_in}", file=sys.stderr)
        return 2
    uit.mkdir(parents=True, exist_ok=True)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s  %(levelname)-7s %(message)s", datefmt="%H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(uit / "log.txt", encoding="utf-8")],
    )

    look = laad_look(args.look)
    lhash = look_hash(look)
    log.info("look: %s (versie %s, hash %s)%s", look["naam"], look["versie"], lhash,
             "" if args.look.exists() else " — standaardwaarden, geen look-bestand gevonden")
    if any(p.suffix.lower() in RAW_EXT for p in map_in.iterdir()) and rawpy is None:
        log.error("Er staan RAW-bestanden in de map, maar rawpy is niet geïnstalleerd: pip install rawpy")
        return 2

    stuur_pad = map_in / "uitsnede.json"
    alle_sturing = {}
    if stuur_pad.exists():
        with open(stuur_pad, encoding="utf-8") as f:
            alle_sturing = json.load(f)

    bronnen = zoek_bronnen(map_in, args.alleen)
    if not bronnen:
        log.warning("Geen foto's gevonden in %s", map_in)
        return 1

    manifest = lees_manifest(uit)
    taken = []
    for bron in bronnen:
        sturing = alle_sturing.get(bron.stem, {})
        if not args.forceer and is_actueel(manifest.get(bron.name), bron, uit, lhash, sturing):
            log.info("overgeslagen (actueel): %s", bron.name)
            continue
        taken.append((bron, uit, look, sturing, args.proef))

    log.info("%d foto's te verwerken, %d al actueel", len(taken), len(bronnen) - len(taken))
    fouten = []

    def verwerkt(resultaat):
        item, fout = resultaat
        if fout:
            log.error("MISLUKT %s", fout)
            fouten.append(fout)
            return
        item["look_hash"] = lhash
        manifest[item["bestand"]] = item
        schrijf_manifest(uit, manifest, look, lhash)  # na elke foto: een onderbreking verliest niets
        log.info("klaar: %-28s %+.2f EV  %5.1fs", item["bestand"], item["belichting_ev"], item["duur_s"])

    if args.werkers > 1 and len(taken) > 1:
        with ProcessPoolExecutor(max_workers=args.werkers) as pool:
            for toekomst in as_completed([pool.submit(_werker, t) for t in taken]):
                verwerkt(toekomst.result())
    else:
        for taak in taken:
            verwerkt(_werker(taak))

    klaar_items = [manifest[b.name] for b in bronnen if b.name in manifest]
    blad = maak_contactblad(klaar_items, uit, look)
    if blad:
        log.info("contactblad: %s (+ genummerde pagina's contactblad_XX.jpg)", blad)
    if args.selectie:
        if not args.selectie_map:
            log.error("--selectie vraagt ook --selectie-map")
            return 2
        kopieer_selectie(args.selectie, klaar_items, uit, args.selectie_map.resolve(), args.met_masters)
    log.info("klaar: %d gelukt, %d mislukt — uitvoer in %s", len(taken) - len(fouten), len(fouten), uit)
    return 1 if fouten else 0


if __name__ == "__main__":
    sys.exit(main())
