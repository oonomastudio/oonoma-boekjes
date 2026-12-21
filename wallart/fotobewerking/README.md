# oonoma fotobewerking — één look voor een hele batch

`oonoma_foto_batch.py` geeft een map foto's (NEF van de D850, of TIFF/JPEG/PNG) allemaal dezelfde warme, verstilde oonoma-look en maakt ze drukklaar voor Prodigi.

## installeren (één keer)

```
pip install numpy pillow rawpy tifffile exifread
```

Zet `oonoma_foto_batch.py` en `oonoma_look.json` samen in bv. `D:\oonoma\02_Systeem\Scripts\`.

> Lukt `pip install rawpy` niet op je Python-versie, zet de NEF's dan eerst om naar 16-bit TIFF (Nikon NX Studio of Darktable). Het script leest TIFF's op dezelfde manier.

## gebruik

```
:: 1. snel proefdraaien op halve resolutie: enkel webbeelden + contactblad
python oonoma_foto_batch.py --in D:\oonoma\fotos\batch_01\ruw --uit D:\oonoma\fotos\batch_01\bewerkt --proef

:: 2. bekijk bewerkt\_proef\contactblad.jpg, pas zo nodig oonoma_look.json aan en draai opnieuw

:: 3. tevreden? volledige export
python oonoma_foto_batch.py --in D:\oonoma\fotos\batch_01\ruw --uit D:\oonoma\fotos\batch_01\bewerkt
```

Opties: `--werkers 2` (twee foto's tegelijk, reken op ±3 GB RAM per werker bij 45 MP), `--forceer` (alles opnieuw) en `--alleen DSC_0012 DSC_0040` (alleen deze foto's).

Een tweede run slaat foto's over die al klaar zijn met dezelfde instellingen. Na een wijziging in `oonoma_look.json` wordt alles opnieuw gemaakt, zodat de hele collectie consistent blijft.

## wat je krijgt

| map / bestand | inhoud |
|---|---|
| `masters\` | 16-bit TIFF, sRGB, volle resolutie, zonder korrel: de bron voor latere uitsnedes |
| `print_30x40\` | 3614 × 4795 px (30×40 cm + 3 mm afloop rondom, 300 DPI), JPEG q95, sRGB, met korrel |
| `print_40x50\` | 4795 × 5976 px (40×50 cm + 3 mm afloop rondom, 300 DPI) |
| `web\` | 2000 px lange zijde, voor shop en Pinterest |
| `contactblad.jpg` | alle foto's naast elkaar: hier keur je of de batch één familie is |
| `manifest.json` / `.csv` | per foto: EXIF (datum, lens, diafragma, sluitertijd, ISO), toegepaste belichting, SHA-256 van bron en uitvoer, relatieve paden. Klaar om in `oonoma.db` in te lezen |
| `log.txt` | volledig verslag, ook van waarschuwingen |

Liggende foto's krijgen automatisch liggende formaten. Heeft een foto te weinig pixels voor een formaat, dan wordt hij opgeschaald en staat er `opgeschaald: true` in het manifest. Met de D850 gebeurt dat nooit.

## de look aanpassen (`oonoma_look.json`)

Alles staat in één bestand. Verhoog `versie` als je iets wijzigt, zodat het manifest vastlegt met welke look een print gemaakt is.

| instelling | wat het doet | standaard |
|---|---|---|
| `belichting.doel_middengrijs` | hoe licht het gemiddelde van elke foto uitkomt | 0.20 |
| `belichting.max_ophelderen_ev` / `max_verdonkeren_ev` | grenzen van de automatische correctie; lichte beelden blijven licht | 2.5 / 0.33 |
| `belichting.hooglicht_ruimte_ev` | hoeveel stops de lucht in de zachte schouder mag lopen: hoger = lichtere, luchtigere beelden | 1.0 |
| `belichting.zwartpunt_sterkte` | haalt de grijze waas van bewolkte dagen weg vóór de matte laag | 1.0 |
| `witbalans.warmte` | warmer (+) of koeler (−) | 0.04 |
| `toon.contrast` | zachte S-curve | 0.18 |
| `toon.middentonen_licht` | tilt de middentonen op: luchtig, high-key | 0.12 |
| `toon.zwart_optillen` / `wit_plafond` | mat: nooit diepzwart, nooit spierwit | 0.035 / 0.02 |
| `kleur.verzadiging` | algemene verzadiging (1 = origineel) | 0.92 |
| `kleur.blauw_ontzadigen` / `blauw_naar_warm` | geen koel blauw: zee en lucht worden warm-neutraal | 0.55 / 0.15 |
| `splittoning` | terracotta in de schaduwen, linnen in de hooglichten | 0.06 / 0.05 |
| `korrel.sterkte` / `grootte` | subtiele analoge korrel, het sterkst in de middentonen | 0.012 / 1.3 |
| `lut.bestand` | optionele `.cube`-LUT (bv. uit Darktable of Resolve), bovenop de look | — |
| `referentie.bestand` | optioneel: één afgewerkte foto waarop de kleuren van de hele batch worden afgestemd | — |

Tip: maak de look op het contactblad van een gemengde batch (zee, bos, stilleven), niet op één foto.

## per foto bijsturen (`uitsnede.json` in de invoermap)

```json
{
  "DSC_0012": { "verticaal": -0.4 },
  "DSC_0040": { "horizontaal": 0.5, "belichting_ev": 0.3 }
}
```

`verticaal` en `horizontaal` lopen van −1 (boven/links) via 0 (midden) tot 1 (onder/rechts) en verschuiven de uitsnede binnen de ademruimte die je bij het fotograferen liet. `belichting_ev` is een extra correctie bovenop de automatische.

## RAW-instellingen

NEF's worden ontwikkeld met de camerawitbalans, zonder automatische helderheid, lineair in 16 bit, met zachte hooglichtreconstructie. Bij RAW+JPEG met dezelfde naam gebruikt het script enkel de NEF.

## een selectie maken

Elke run maakt naast `contactblad.jpg` ook genummerde pagina's `contactblad_01.jpg`, `contactblad_02.jpg`, … (20 foto's per pagina, groot genoeg om scherpte te beoordelen). Kies de nummers en kopieer ze in één keer:

```
python oonoma_foto_batch.py --in ...\origineel --uit ...\bewerkt --selectie 3 7 12 DSC_0123 --selectie-map ...\selectie
```

Er wordt niets opnieuw bewerkt (alles is al actueel); de prints en webbeelden van de gekozen foto's gaan naar de selectiemap, met een `selectie.txt` als lijst. `--met-masters` kopieert ook de 16-bit masters (±150 MB per foto). Werkt enkel na een volledige export, niet na `--proef`.
