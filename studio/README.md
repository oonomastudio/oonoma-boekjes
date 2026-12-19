# oonoma studio

Een eenvoudige, Nederlandstalige interface voor
[MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo), gemaakt om
de verhalen uit de oonoma-boekjes om te zetten in korte video's.

## Wat het doet

1. **tekst**: kies een verhaal uit een boekje en klik aan welke delen
   voorgelezen worden: motto, voorwoord, songtekst, kerngedachten, slotgedachte
   of de vraag om mee te nemen. Je kunt ook je eigen tekst plakken of
   MoneyPrinterTurbo een script laten schrijven. Het script blijft altijd te
   bewerken, met een woordtelling en een geschatte duur.
2. **beeld & stem**: kies een sfeer (stil, helder of levendig), het formaat,
   een Nederlandse of Vlaamse stem, het tempo, de muziek en de ondertitels.
   Onder *meer instellingen* staan de shotlengte, de overgangen, het lettertype
   enzovoort.
3. **maken**: start de video, volg de voortgang en bekijk of download het
   resultaat. Eerder gemaakte video's staan eronder.

Je instellingen worden in de browser onthouden. Als je de pagina sluit terwijl
er een video wordt gemaakt, pakt de studio die bij het openen weer op.

## Starten

1. Start MoneyPrinterTurbo's API, zoals in de eigen handleiding van
   MoneyPrinterTurbo (standaard op poort 8080):

   ```bash
   cd MoneyPrinterTurbo
   python main.py
   ```

   Vul in MoneyPrinterTurbo's `config.toml` minstens een `pexels_api_keys` in
   (voor de beelden). Een LLM-sleutel is alleen nodig voor *laat AI schrijven*,
   *stel voor* of lege zoekwoorden.

2. Start de studio (alleen Python 3 nodig, geen extra pakketten):

   ```bash
   python3 studio/server.py
   ```

3. Open <http://127.0.0.1:8090>.

### Instellingen

| variabele     | standaard               | betekenis                                              |
|---------------|-------------------------|--------------------------------------------------------|
| `MPT_URL`     | `http://127.0.0.1:8080` | adres van de MoneyPrinterTurbo-API                     |
| `MPT_API_KEY` | (leeg)                  | `app.api_key` uit MoneyPrinterTurbo's `config.toml`, als die is ingesteld |
| `STUDIO_PORT` | `8090`                  | poort van de studio                                    |
| `STUDIO_HOST` | `127.0.0.1`             | `0.0.0.0` om de studio op je netwerk beschikbaar te maken |

De studio stuurt de API-aanroepen zelf door naar MoneyPrinterTurbo. Je hoeft
daar dus geen CORS in te stellen, en de API-sleutel komt niet in de browser.

## Verhalen bijwerken

`stories.json` wordt uit de PDF's gehaald. Draai dit opnieuw na nieuwe of
gewijzigde boekjes:

```bash
python3 studio/extract_stories.py
```

Hiervoor is `pdftotext` (poppler-utils) of `pip install pypdf` nodig.
