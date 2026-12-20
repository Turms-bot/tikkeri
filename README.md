# Tikkeri

Talouspodcastit ja -videot yhdellä sivulla. Sivu on staattinen. GitHub Actions hakee syötteet tunnin välein ja tallentaa ne tiedostoon `data/feed.json`, ja GitHub Pages näyttää sivun ilmaiseksi.

## Tiedostot

| Tiedosto | Mitä tekee |
|---|---|
| `index.html` | Itse sivu (välilehdet, suodattimet, soitin, video) |
| `sources.json` | Lähteet ja suodatusasetukset. Tätä muokkaat, kun lisäät tai poistat lähteitä. |
| `scripts/fetch_feeds.py` | Hakee syötteet ja kirjoittaa `data/feed.json`:n |
| `.github/workflows/update.yml` | Ajastus: ajaa skriptin tunnin välein |
| `manifest.webmanifest`, `icon*` | Kotinäytön kuvake puhelimeen |

## Käyttöönotto (noin 15 min)

1. **Luo GitHub-tili** osoitteessa github.com, jos sinulla ei vielä ole.
2. **Uusi repo:** oikean yläkulman + → *New repository*. Nimi esim. `tikkeri`, valitse **Public** (ilmainen GitHub Pages vaatii julkisen repon) → *Create repository*.
3. **Lataa tiedostot:** repon sivulla *uploading an existing file* → raahaa kaikki puretun kansion tiedostot ja kansiot → *Commit changes*.
   - **Huom, Mac:** `.github`-kansio on piilotettu Finderissa, joten se jää helposti pois. Tarkista, että repossa näkyy `.github/workflows/update.yml`. Jos ei näy: repon *Actions*-välilehti → *set up a workflow yourself* → nimeä tiedosto `update.yml` → liitä `update.yml`:n sisältö → *Commit changes*. (Finderissa piilotiedostot saa näkyviin näppäimillä Cmd + Shift + .)
4. **Kirjoitusoikeus Actionsille:** *Settings* → *Actions* → *General* → *Workflow permissions* → **Read and write permissions** → *Save*.
5. **Ensimmäinen haku:** *Actions* → *Päivitä syötteet* → *Run workflow*. Ajo kestää noin minuutin. Sen jälkeen repossa on `data/feed.json`.
6. **Sivu verkkoon:** *Settings* → *Pages* → *Source: Deploy from a branch* → *Branch: main*, kansio `/ (root)` → *Save*. Minuutin päästä sivu on osoitteessa `https://<käyttäjänimi>.github.io/tikkeri/`.
7. **Puhelimeen:** avaa osoite puhelimen selaimessa → *Jaa* → *Lisää Koti-valikkoon* (iPhone) tai ⋮ → *Lisää aloitusnäyttöön* (Android).

Tämän jälkeen sivu päivittyy itsestään tunnin välein. Jos joku lähde ei vastaa, sen edelliset jaksot jäävät näkyviin. *Actions*-välilehden lokista näkee, mikä lähde epäonnistui.

## Löydöt ja videoiden kestot (valinnainen, ilmainen)

Ilman API-avainta kaikki muu toimii, mutta Löydöt-välilehti on tyhjä eikä YouTube-videoiden kestoja näytetä.

1. Mene osoitteeseen console.cloud.google.com ja kirjaudu Google-tilillä.
2. Luo uusi projekti (esim. `tikkeri`).
3. *APIs & Services* → *Library* → hae **YouTube Data API v3** → *Enable*.
4. *APIs & Services* → *Credentials* → *Create credentials* → *API key*. Rajoita avain kohdassa *API restrictions* vain YouTube Data API v3:een.
5. GitHubissa: *Settings* → *Secrets and variables* → *Actions* → *New repository secret*. Nimi `YT_API_KEY`, arvoksi avain.

Ilmainen kiintiö on 10 000 yksikköä päivässä. Tikkeri käyttää noin 3 000: Löydöt-haku joka 4. tunti ja kestojen haku joka tunti.

## Lähteiden muokkaus

Avaa `sources.json` GitHubissa → kynäkuvake → muokkaa → *Commit changes*. Muutos näkyy seuraavassa tunnin ajossa, tai heti jos ajat workflow'n käsin.

- **Podcast:** `{"id": "lyhyt-nimi", "name": "Näkyvä nimi", "lang": "fi", "type": "podcast", "rss": "https://…"}`
- **YouTube:** `{"id": "…", "name": "…", "lang": "fi", "type": "youtube", "channel_id": "UC…"}`
- `"include": "talous_fi"` näyttää vain jaksot, joiden otsikossa tai kuvauksessa on talousaiheinen sana (sanalista on `keyword_sets`-kohdassa).
- `"min_minutes": 10` piilottaa lyhyet videot (vaatii API-avaimen).
- `"max_items": 12` rajaa näytettävien jaksojen määrän. Oletus on 10.
- `"enabled": false` piilottaa lähteen poistamatta sitä. Valmiina pois päältä ovat Sijoituskästi ja Vain Talouselämää.

**Podcastin RSS-osoitteen löytää** hakemalla verkosta "podcastin nimi RSS", tai pyydä Claudea etsimään se.
**YouTube-kanavan ID:n löytää** avaamalla kanavan sivun → *Lisää* (kuvauksen kohdalla) → *Jaa kanava* → *Kopioi kanavan tunnus*.

Löydöt-välilehden **Seuraa kanavaa** tallentuu vain kyseiseen selaimeen. Pysyvästi kanavan saa seurantaan lisäämällä sen `sources.json`:iin.

## Huomioita

- Kauppalehden Markkinaraatia ei näytä enää tulevan YouTubeen. Mukana on koko Kauppalehden kanava (yli 10 min videot) ja Pörssitoimitus-podcast.
- Viisas Raha ja Puheenaihe haetaan podcastina, koska sama sisältö tulee myös YouTubeen ja muuten jaksot näkyisivät kahdesti.
- Kuuntelukohta, kuunnellut jaksot ja toistonopeus tallentuvat selaimeen laitekohtaisesti.
