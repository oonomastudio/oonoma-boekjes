#!/usr/bin/env python3
"""Haalt de verhalen uit de oonoma-PDF's en schrijft ze naar stories.json.

Elk verhaal-PDF heeft dezelfde opbouw: titelpagina, motto, voorwoord,
songtekst, kerngedachten, verdieping, slotgedachte en 'in stilte mee te
nemen'. We lezen de PDF per pagina; de eerste regel van een pagina bepaalt
of er een nieuwe sectie begint.

Gebruik:  python3 studio/extract_stories.py
Vereist:  `pdftotext` (poppler-utils) of het Python-pakket `pypdf`.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "stories.json"

SECTION_HEADINGS = {
    "voorwoord": "voorwoord",
    "songtekst": "songtekst",
    "kerngedachte": "kerngedachten",
    "verdieping": "verdieping",
    "slotgedachte": "slotgedachte",
    "in stilte mee te nemen": "reflectie",
}
FOOTER = re.compile(r"^oonoma\s+·")
PAGE_NO = re.compile(r"^\d+$")
COLOFON = re.compile(r"©|^\d{3}\s+·")


def page_texts(pdf: Path) -> list[str]:
    if shutil.which("pdftotext"):
        raw = subprocess.run(
            ["pdftotext", str(pdf), "-"], capture_output=True, text=True, check=True
        ).stdout
        pages = raw.split("\f")
        return pages[:-1] if pages and not pages[-1].strip() else pages
    try:
        from pypdf import PdfReader
    except ImportError:
        sys.exit("Installeer poppler-utils (pdftotext) of `pip install pypdf`.")
    return [p.extract_text() or "" for p in PdfReader(str(pdf)).pages]


def clean_lines(text: str) -> list[str]:
    lines = []
    for line in text.splitlines():
        s = line.strip()
        if not s or FOOTER.match(s) or PAGE_NO.match(s) or COLOFON.search(s):
            continue
        lines.append(s)
    return lines


def join_prose(lines: list[str]) -> str:
    """Voegt afgebroken PDF-regels samen tot alinea's."""
    out: list[str] = []
    for line in lines:
        if out and out[-1] and not out[-1].endswith((".", "!", "?", ":", "”", '"')) \
                and not line.startswith(("[", "“", "deel ")):
            if out[-1].endswith("-") and not out[-1].endswith(" -"):
                out[-1] = out[-1][:-1] + line
            else:
                out[-1] += " " + line
        else:
            out.append(line)
    return "\n".join(out)


def split_heading(lines: list[str]) -> dict:
    """Leidende regels in kleine letters vormen de kop; daarna begint de proza."""
    i = 0
    while i < len(lines) and lines[i][:1].islower():
        i += 1
    return {"heading": " ".join(lines[:i]), "text": join_prose(lines[i:])}


def parse_song(lines: list[str]) -> str:
    """Songtekst: behoud regels, verwijder 'deel N' en dubbele titel."""
    kept = [l for l in lines if not re.match(r"^deel \d+$", l, re.I)]
    text = "\n".join(kept)
    text = re.sub(r"\n?(\[[^\]]+\])", r"\n\n\1", text).strip()
    return text


def parse_story(pdf: Path, collection: str) -> dict:
    pages = [clean_lines(p) for p in page_texts(pdf)]
    pages = [p for p in pages if p]
    title_page, rest = pages[0], pages[1:]
    title = title_page[0]
    subtitle = " ".join(title_page[1:])

    motto = ""
    if rest and rest[0][0].lower() not in SECTION_HEADINGS:
        motto = " ".join(rest[0]).strip("“” ")
        rest = rest[1:]

    sections: dict[str, list[list[str]]] = {}
    current = None
    for lines in rest:
        head = lines[0].lower()
        if head in SECTION_HEADINGS:
            current = SECTION_HEADINGS[head]
            sections.setdefault(current, []).append(lines[1:])
        elif current:
            sections[current][-1].extend(lines)

    def blocks(key: str) -> list[list[str]]:
        return sections.get(key, [])

    result: dict = {
        "id": pdf.stem,
        "collection": collection,
        "title": title,
        "subtitle": subtitle,
        "motto": motto,
        "sections": {},
    }
    sec = result["sections"]

    if blocks("voorwoord"):
        sec["voorwoord"] = split_heading(blocks("voorwoord")[0])
    if blocks("songtekst"):
        lines = blocks("songtekst")[0]
        if lines and lines[0].lower() == title.lower():
            lines = lines[1:]
        sec["songtekst"] = parse_song(lines)
    if blocks("kerngedachten"):
        sec["kerngedachten"] = [
            k for k in map(split_heading, blocks("kerngedachten")) if k["text"]
        ]
    if blocks("slotgedachte"):
        sec["slotgedachte"] = split_heading(blocks("slotgedachte")[0])
    if blocks("reflectie"):
        sec["reflectie"] = join_prose(blocks("reflectie")[0])
    return result


def main() -> None:
    stories = []
    for coll_dir in sorted(p for p in ROOT.iterdir() if p.is_dir() and re.match(r"^\d{3}_", p.name)):
        collection = coll_dir.name[4:].replace("_", " ")
        for story_dir in sorted(p for p in coll_dir.iterdir() if p.is_dir()):
            pdf = story_dir / f"{story_dir.name}.pdf"
            if pdf.exists():
                stories.append(parse_story(pdf, collection))
    OUT.write_text(json.dumps(stories, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(stories)} verhalen geschreven naar {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
