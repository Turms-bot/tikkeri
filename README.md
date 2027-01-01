# Tikkeri

Talouspodcastit ja -videot yhdellä sivulla. Sivu on staattinen. GitHub Actions hakee syötteet Suomen aikaa klo 8–21 välillä (tavoite tunnin välein, käytännössä GitHub ajaa harvemmin) ja tallentaa ne tiedostoon `data/feed.json`, ja GitHub Pages näyttää sivun ilmaiseksi.

## Tiedostot

| Tiedosto | Mitä tekee |
|---|---|
| `index.html` | Itse sivu (välilehdet, suodattimet, soitin, video) |
| `sources.json` | Lähteet ja suodatusasetukset. Tätä muokkaat, kun lisäät tai poistat lähteitä. |
| `scripts/fetch_feeds.py` | Hakee syötteet ja kirjoittaa `data/feed.json`:n |
| `scripts/briefs.py` | Sähkeet: pitkien YouTube-jaksojen tiivistelmät Geminillä |
| `scripts/companies.py` | Yhtiölista, jolla jaksot jaetaan Talous- ja Yhtiöt-välilehdille |
| `.github/workflows/update.yml` | Ajastus: ajaa skriptin klo 8–21 (Suomen aikaa), ei öisin |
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

Tämän jälkeen sivu päivittyy itsestään päiväsaikaan. GitHubin ajastukset viivästyvät ja jäävät usein väliin, joten todellisuudessa päivityksiä tulee muutamia päivässä. *Run workflow* ajaa päivityksen heti kellonajasta riippumatta. Jos joku lähde ei vastaa, sen edelliset jaksot jäävät näkyviin. *Actions*-välilehden lokista näkee, mikä lähde epäonnistui.

## YouTube API -avain (videoiden kestot ja haku)

Ilman API-avainta YouTube-videoiden kestoja ei näytetä ja YouTuben RSS-katkokset vaikuttavat enemmän. (Löydöt-välilehti poistettiin käytöstä 27.12.2026; sen voi palauttaa asettamalla `discover.enabled: true`, mutta käyttöliittymä on poistettu.)

1. Mene osoitteeseen console.cloud.google.com ja kirjaudu Google-tilillä.
2. Luo uusi projekti (esim. `tikkeri`).
3. *APIs & Services* → *Library* → hae **YouTube Data API v3** → *Enable*.
4. *APIs & Services* → *Credentials* → *Create credentials* → *API key*. Rajoita avain kohdassa *API restrictions* vain YouTube Data API v3:een.
5. GitHubissa: *Settings* → *Secrets and variables* → *Actions* → *New repository secret*. Nimi `YT_API_KEY`, arvoksi avain.

Ilmainen kiintiö on 10 000 yksikköä päivässä. Kun Löydöt on pois käytöstä, Tikkeri käyttää siitä vain murto-osan.

## Lähteiden muokkaus

Avaa `sources.json` GitHubissa → kynäkuvake → muokkaa → *Commit changes*. Muutos näkyy seuraavassa tunnin ajossa, tai heti jos ajat workflow'n käsin.

- **Podcast:** `{"id": "lyhyt-nimi", "name": "Näkyvä nimi", "lang": "fi", "type": "podcast", "rss": "https://…"}`
- **YouTube:** `{"id": "…", "name": "…", "lang": "fi", "type": "youtube", "channel_id": "UC…"}`
- `"include": "talous_fi"` näyttää vain jaksot, joiden otsikossa tai kuvauksessa on talousaiheinen sana (sanalista on `keyword_sets`-kohdassa).
- `"min_minutes": 10` piilottaa lyhyet videot (vaatii API-avaimen).
- `"max_items": 12` rajaa näytettävien jaksojen määrän. Oletus on 10.
- `"title_include": ["Sijoituspodi"]` näyttää vain jaksot, joiden otsikossa on jokin listan sanoista.
- `"category": "yleinen"` vie lähteen kaikki jaksot Talous-välilehdelle; oletuksena (`auto`) jakso menee Yhtiöt-välilehdelle, jos sen otsikko käsittelee yhtä yhtiötä.
- `"enabled": false` piilottaa lähteen poistamatta sitä.

**Yhtiöt-välilehti:** jakso tunnistetaan yhtiökohtaiseksi, jos otsikon alussa on yhtiön nimi tai otsikossa on yksi yhtiö ja sana kuten tulos, osake, toimitusjohtaja tai Q3. Jos jokin yhtiö puuttuu, lisää se tiedostoon `scripts/companies.py`.

**Tuplat:** jos sama jakso tulee sekä podcastina että YouTubeen, näytetään podcast ja soittimeen tulee Video-nappi.

**Podcastin RSS-osoitteen löytää** hakemalla verkosta "podcastin nimi RSS", tai pyydä Claudea etsimään se.
**YouTube-kanavan ID:n löytää** avaamalla kanavan sivun → *Lisää* (kuvauksen kohdalla) → *Jaa kanava* → *Kopioi kanavan tunnus*.


## Huomioita

- Kauppalehden Markkinaraatia ei näytä enää tulevan YouTubeen. Mukana on koko Kauppalehden kanava (yli 10 min videot) ja Pörssitoimitus-podcast.
- Viisas Raha ja Puheenaihe haetaan podcastina, koska sama sisältö tulee myös YouTubeen ja muuten jaksot näkyisivät kahdesti.
- Kuuntelukohta, kuunnellut jaksot ja toistonopeus tallentuvat selaimeen laitekohtaisesti.

## Sähkeet (pitkien videoiden tiivistelmät)

Kun seuratulle kanavalle tulee yli 10 minuutin jakso, Gemini katsoo sen ja kirjoittaa tiivistelmän: otsikon, ingressin, aiheittaiset osiot aikaleimoineen, keskeiset väitteet ja henkilöt. Tiivistelmät tallentuvat tiedostoon `data/briefs.json`, ja ne näkyvät Sähkeet-napin takana. Jokainen jakso tiivistetään vain kerran.

Tarvitaan `GEMINI_API_KEY`-salaisuus (ilmainen avain: aistudio.google.com → Get API key). Kanavat ja kieli (`"language": "fi"` tai `"en"`) asetetaan `sources.json`:n kohdassa `briefs`. Uuden kanavan saa lisäämällä `channels`-listaan rivin, jossa on kanavan nimi ja `channel_id`.

## Kirjoitetut analyysit ja viranomaistiedotteet

`briefs.articles` hakee kirjoitettuja analyyseja (BOFIT, Re: Russia, Carnegie Politika, UPI:n julkaisut). Ne tiivistetään samaan muotoon kuin videot ja näkyvät Tiivistelmät-paneelissa merkinnällä *Artikkeli*. UPI:n julkaisuista tiivistetään PDF-raportti, jos sellainen on. Lähdetyypit: `rss`, `html_list` (listasivu + `link_regex`) ja `wp_json` (WordPress-rajapinta).
- `json_api`: JSON-rajapinta (esim. Försvarsmaktenin uutiset), kentät määritellään `fields`-kohdassa.

`official` hakee Puolustusvoimien ja Rajavartiolaitoksen tiedotteet. Ne näkyvät sellaisenaan Turvallisuus-välilehden yläosassa. Rekrytointi- ja juhlatiedotteet suodatetaan pois (`tiedote_pois`).

### Podcastit tiivistelmiin

`briefs.podcasts` tiivistää podcast-jaksot äänestä (esim. Maanpuolustuskorkeakoulun Sotataidon ytimessä). Jakso ladataan, siirretään Geminin Files API:in, tiivistetään samalla ohjeella kuin videot ja poistetaan Geministä heti perään. Asetukset: `rss`, `topic`, `lookback_days`, `max_minutes`, `max_items`. Jaksojen kesto lasketaan samaan päiväbudjettiin kuin videot.

### Maailma viikolla (Uutiset-paneelin toinen välilehti)

`scripts/world.py` kerää joka ajossa kansainvälisten lähteiden (France 24, Al Jazeera, BBC World, The New Humanitarian, Crisis Group) otsikot viikon pooliin (`data/world_pool.json`). Kerran viikossa, maanantain ensimmäisellä ajolla, Gemini valitsee niistä 6–8 globaalisti merkittävää aihetta, jotka jäävät pohjoismaisessa mediassa helposti vähälle huomiolle, ja kirjoittaa niistä suomenkielisen koosteen (`data/world.json`, 8 viimeistä viikkoa). Aiheet, joille Gemini ei pysty osoittamaan lähdettä materiaalista, jätetään pois. Asetukset ovat `sources.json`-tiedoston `world`-osiossa.
