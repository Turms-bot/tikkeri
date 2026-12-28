"""Sähkeet: pitkien YouTube-jaksojen tiivistelmät Gemini API:lla.

Kutsutaan fetch_feeds.py:stä. Tarvitsee ympäristömuuttujat GEMINI_API_KEY ja
YT_API_KEY. Tallentaa tiedostoon data/briefs.json. Jokainen video tiivistetään
vain kerran; epäonnistunutta yritetään enintään kolme kertaa.
"""
import base64
import hashlib
import html as htmlmod
import json
import os
import re
import time
import xml.etree.ElementTree as ET
from urllib.parse import urljoin
import urllib.parse
from datetime import timedelta

GEMINI = "https://generativelanguage.googleapis.com/v1beta/"

PROMPT_FI = """Olet kokenut suomalainen uutistoimittaja. Katso ja kuuntele tämä YouTube-video ja kirjoita siitä tiivistelmä suomalaiselle lukijalle, joka ei ehdi katsoa videota.

Kieli: kirjoita sujuvaa, luontevaa ja huoliteltua yleiskieltä kuin STT:n tai Ylen uutisessa. Vältä anglismeja ja käännöskieltä. Käytä lyhyitä, selkeitä virkkeitä. Venäläiset nimet suomalaisen translitteroinnin mukaan (esim. Putin, Medvedev, Peskov).

Lähdekritiikki: tämä on kanavan oma näkemys, ei varmistettua tietoa. Erottele selvästi tapahtuneet, varmistetut asiat puhujien arvioista ja ennusteista. Kirjoita väitteet ja arviot niin, että lukija näkee kenen ne ovat ("kanavan mukaan", "juontajan arvion mukaan", "vieras X:n mukaan"). Älä lisää mitään, mitä videossa ei sanota. Jos et ole varma nimestä tai luvusta, jätä se pois.

Palauta pelkkä JSON tässä muodossa:
{
  "title": "uutismainen otsikko, enintään 90 merkkiä",
  "lead": "ingressi: 2–3 virkettä siitä, mistä jaksossa on kyse ja mikä on sen pääviesti",
  "sections": [
    {"heading": "lyhyt väliotsikko", "start": "MM:SS tai H:MM:SS kohdasta, jossa aihe alkaa", "text": "3–5 virkettä aiheesta"}
  ],
  "claims": ["3–5 keskeisintä väitettä tai arviota, kukin yhtenä virkkeenä ja omistettuna puhujalle"],
  "people": ["videolla puhuvat tai keskeisesti mainitut henkilöt muodossa 'Nimi – rooli'"]
}
Tee 3–7 osiota jakson pituuden mukaan."""

PROMPT_EN = """You are an experienced news editor. Watch and listen to this YouTube video and write a summary for a reader who has no time to watch it.

Write clear, concise news English. Attribute opinions and claims to the speaker ("according to the host", "the guest argues"). Do not add anything not said in the video; omit names or figures you are unsure of.

Return JSON only:
{
  "title": "news-style headline, max 90 characters",
  "lead": "2-3 sentences: what the episode is about and its main message",
  "sections": [{"heading": "short subheading", "start": "MM:SS or H:MM:SS where the topic starts", "text": "3-5 sentences"}],
  "claims": ["3-5 key claims or assessments, one sentence each, attributed"],
  "people": ["'Name – role' for speakers and central figures"]
}
Make 3-7 sections depending on length."""


PROMPT_ART_FI = """Olet kokenut suomalainen uutistoimittaja. Lue alla oleva artikkeli tai raportti ja kirjoita siitä tiivistelmä suomalaiselle lukijalle.

Kieli: sujuvaa, luontevaa ja huoliteltua yleiskieltä kuin STT:n tai Ylen uutisessa. Vältä anglismeja ja käännöskieltä. Venäläiset nimet suomalaisen translitteroinnin mukaan.

Lähdekritiikki: erottele tosiasiat kirjoittajan arvioista ja ennusteista, ja kirjoita arviot niin, että lukija näkee kenen ne ovat ("kirjoittajan mukaan", "raportin arvion mukaan"). Älä lisää mitään, mitä tekstissä ei sanota. Jos et ole varma nimestä tai luvusta, jätä se pois.

Palauta pelkkä JSON:
{
  "title": "uutismainen otsikko, enintään 90 merkkiä",
  "lead": "ingressi: 2–3 virkettä tekstin aiheesta ja pääviestistä",
  "sections": [{"heading": "lyhyt väliotsikko", "text": "3–5 virkettä"}],
  "claims": ["3–5 keskeisintä väitettä tai arviota, kukin yhtenä virkkeenä ja omistettuna kirjoittajalle"],
  "people": ["tekstin kirjoittajat ja keskeiset henkilöt muodossa 'Nimi – rooli'"]
}
Lyhyestä tekstistä tee 1–3 osiota, pitkästä raportista 3–7."""

PROMPT_ART_EN = """You are an experienced news editor. Read the article or report below and summarise it.
Write clear news English. Separate facts from the author's assessments and attribute them. Do not add anything not in the text.
Return JSON only: {"title": "...", "lead": "2-3 sentences", "sections": [{"heading": "...", "text": "3-5 sentences"}], "claims": ["3-5 attributed claims"], "people": ["'Name – role'"]}
Short text: 1-3 sections; long report: 3-7."""


def _ts_to_sec(ts):
    if not ts:
        return None
    parts = [p for p in re.split(r"[:.]", str(ts).strip()) if p.isdigit()]
    if not parts or len(parts) > 3:
        return None
    sec = 0
    for p in parts:
        sec = sec * 60 + int(p)
    return sec


def pick_models(get_json, key, wanted):
    """Palauttaa mallit paremmuusjärjestyksessä. 'auto' = vakaat Flash-mallit uusimmasta alkaen;
    jos yksi on ruuhkautunut, kokeillaan seuraavaa."""
    if wanted and wanted != "auto":
        return [wanted] if isinstance(wanted, str) else list(wanted)
    data = get_json(GEMINI + "models?pageSize=200&key=" + urllib.parse.quote(key))
    found = []
    for m in data.get("models", []):
        name = m.get("name", "").replace("models/", "")
        if "generateContent" not in m.get("supportedGenerationMethods", []):
            continue
        if "flash" not in name or any(x in name for x in ("lite", "image", "tts", "live", "audio", "thinking", "exp")):
            continue
        ver = tuple(int(x) for x in re.findall(r"\d+", name.split("flash")[0])[:2]) or (0,)
        preview = "preview" in name
        score = (not preview, ver, -len(name))  # vakaa versio ennen previewta
        found.append((score, name))
    found.sort(reverse=True)
    names = [n for _, n in found][:4]
    return names or ["gemini-2.5-flash"]


TRANSIENT = ("HTTP 429", "HTTP 500", "HTTP 502", "HTTP 503", "HTTP 504", "timed out", "UNAVAILABLE", "RESOURCE_EXHAUSTED")


PROMPT_TR_FI = """Käännä seuraavat viranomaistiedotteiden otsikot ja tiivistelmät suomeksi.
Käännä tarkasti ja asiallisesti: älä lisää, poista tai tulkitse mitään. Säilytä nimet, alusten nimet,
yksiköiden lyhenteet, päivämäärät ja luvut sellaisinaan. Käytä suomalaista vakiintunutta termiä,
jos sellainen on (esim. Försvarsmakten = Ruotsin puolustusvoimat, Kustbevakningen = Ruotsin rannikkovartiosto,
Marinen = Ruotsin merivoimat, Flygvapnet = Ruotsin ilmavoimat).
Palauta JSON-lista samassa järjestyksessä: [{"title": "...", "summary": "..."}, ...]. Tyhjä tiivistelmä pysyy tyhjänä.

TIEDOTTEET:
"""


def translate_fi(post_json, key, models, rows, log, timeout=90):
    """Kääntää listan {title, summary} suomeksi yhdellä kutsulla (enintään 25 kerrallaan)."""
    out = []
    for i in range(0, len(rows), 25):
        chunk = rows[i:i + 25]
        body = {"contents": [{"parts": [{"text": PROMPT_TR_FI + json.dumps(chunk, ensure_ascii=False)}]}],
                "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"}}
        last = None
        for m in models[:3]:
            try:
                res = post_json(GEMINI + f"models/{m}:generateContent", body, {"x-goog-api-key": key}, timeout=timeout)
                text = "".join(p.get("text", "") for p in res["candidates"][0]["content"]["parts"])
                data = json.loads(re.sub(r"^```(?:json)?|```$", "", text.strip()).strip())
                if not isinstance(data, list) or len(data) != len(chunk):
                    raise ValueError("käännöksiä eri määrä kuin tiedotteita")
                out += data
                break
            except Exception as ex:  # noqa: BLE001
                last = ex
                log(f"  käännös {m}: {str(ex)[:120]}")
        else:
            raise last
    return out


def summarize_any(post_json, key, models, url, lang, log, deadline, article=None, max_call=240, audio=None):
    """Kokeilee malleja järjestyksessä; ruuhkaan odotetaan hetki ja yritetään uudelleen.
    deadline = time.monotonic()-hetki, jonka jälkeen uutta yritystä ei aloiteta."""
    last = None
    for m in models:
        for attempt in range(2):
            left = deadline - time.monotonic()
            if left < min(90, max_call):
                raise last or TimeoutError("aikaraja täynnä (timed out)")
            try:
                return summarize(post_json, key, m, url, lang, timeout=min(max_call, left - 30), article=article, audio=audio), m
            except Exception as ex:  # noqa: BLE001
                last = ex
                msg = str(ex)
                if "timed out" in msg.lower() and article is not None:
                    log(f"  {m} aikakatkaisu, vaihdetaan mallia")
                    break  # hidas vastaus: kokeillaan seuraavaa mallia heti
                if any(t in msg for t in TRANSIENT):
                    log(f"  {m} ruuhkautunut, {'odotetaan' if attempt == 0 else 'vaihdetaan mallia'}")
                    if attempt == 0 and deadline - time.monotonic() > 150:
                        time.sleep(20)
                    continue
                if "HTTP 404" in msg or "not found" in msg.lower() or "not supported" in msg.lower():
                    break  # malli ei käy, seuraava
                raise
    raise last


_NO_THINK_CFG = set()


def summarize(post_json, key, model, url, lang, timeout=240, article=None, audio=None):
    if audio is not None:  # podcast-jakso Geminin Files API:n kautta
        prompt = PROMPT_FI if lang == "fi" else PROMPT_EN
        prompt = (prompt.replace("Katso ja kuuntele tämä YouTube-video", "Kuuntele tämä podcast-jakso")
                  .replace("ei ehdi katsoa videota", "ei ehdi kuunnella jaksoa")
                  .replace("Watch and listen to this YouTube video", "Listen to this podcast episode")
                  .replace("no time to watch it", "no time to listen to it")
                  .replace("videossa", "jaksossa").replace("videolla", "jaksossa").replace("the video", "the episode"))
        parts = [{"file_data": {"file_uri": audio["uri"], "mime_type": audio["mime"]}}, {"text": prompt}]
    elif article is None:
        parts = [{"file_data": {"file_uri": url, "mime_type": "video/*"}},
                 {"text": PROMPT_FI if lang == "fi" else PROMPT_EN}]
    else:
        parts = [{"text": PROMPT_ART_FI if lang == "fi" else PROMPT_ART_EN}]
        if article.get("pdf"):
            parts.append({"inline_data": {"mime_type": "application/pdf", "data": base64.b64encode(article["pdf"]).decode()}})
        if article.get("text"):
            parts.append({"text": "ARTIKKELI:\n" + article["text"][:30000]})
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"},
    }
    if article is not None and article.get("thinking") and model not in _NO_THINK_CFG:
        body["generationConfig"]["thinkingConfig"] = {"thinkingLevel": article["thinking"]}  # valinnainen, oletuksena mallin oma taso
    try:
        res = post_json(GEMINI + f"models/{model}:generateContent", body, {"x-goog-api-key": key}, timeout=timeout)
    except Exception as ex:  # noqa: BLE001
        if "thinkingConfig" in body["generationConfig"] and "HTTP 400" in str(ex):
            _NO_THINK_CFG.add(model)  # malli ei tue asetusta: ilman sitä
            del body["generationConfig"]["thinkingConfig"]
            res = post_json(GEMINI + f"models/{model}:generateContent", body, {"x-goog-api-key": key}, timeout=timeout)
        else:
            raise
    parts = res["candidates"][0]["content"]["parts"]
    text = "".join(p.get("text", "") for p in parts)
    text = re.sub(r"^```(?:json)?|```$", "", text.strip()).strip()
    out = json.loads(text)
    secs = []
    for s in out.get("sections", [])[:8]:
        if s.get("heading") and s.get("text"):
            secs.append({"heading": str(s["heading"])[:120], "text": str(s["text"])[:1200],
                         "start": _ts_to_sec(s.get("start"))})
    return {
        "title": str(out.get("title", ""))[:140],
        "lead": str(out.get("lead", ""))[:700],
        "sections": secs,
        "claims": [str(c)[:400] for c in out.get("claims", [])][:6],
        "people": [str(p)[:120] for p in out.get("people", [])][:10],
    }


# ---------- Artikkelit ----------

def _strip(s):
    s = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", s or "")
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", htmlmod.unescape(s)).strip()


def _meta(page, prop):
    m = re.search(r'<meta[^>]+(?:property|name)="%s"[^>]+content="([^"]*)"' % re.escape(prop), page) or \
        re.search(r'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="%s"' % re.escape(prop), page)
    return htmlmod.unescape(m.group(1)) if m else None


def _page_info(get, url, parse_date):
    """Hakee artikkelisivun: otsikko, päivä, kuva, teksti kappaleista ja mahdollinen PDF-linkki."""
    page = get(url).decode("utf-8", "replace")
    title = _meta(page, "og:title") or _strip((re.search(r"(?is)<h1[^>]*>(.*?)</h1>", page) or re.search(r"(?is)<title>(.*?)</title>", page) or [None, ""])[1])
    date = None
    for cand in (_meta(page, "article:published_time"), _meta(page, "date"),
                 (re.search(r'"datePublished"\s*:\s*"([^"]+)"', page) or [None, None])[1]):
        date = parse_date(cand) if cand else None
        if date:
            break
    if not date:
        m = re.search(r'<time[^>]*datetime="([^"]+)"', page)
        date = parse_date(m.group(1)) if m else None
    if not date:  # "Published: November 26, 2026"
        m = re.search(r"\b(January|February|March|April|May|June|July|August|September|October|November|December) (\d{1,2}), (20\d\d)\b", page)
        if m:
            mon = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
                   "October", "November", "December"].index(m.group(1)) + 1
            date = parse_date(f"{m.group(3)}-{mon:02d}-{int(m.group(2)):02d}T08:00:00Z")
    if not date:
        m = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(20\d\d)\b", page)
        if m:
            date = parse_date(f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}T08:00:00Z")
    paras = [_strip(p) for p in re.findall(r"(?is)<p[^>]*>(.*?)</p>", page)]
    text = "\n".join(p for p in paras if len(p) > 60)
    pdfs = [htmlmod.unescape(u) for u in re.findall(r'href="([^"]+\.pdf(?:\?[^"]*)?)"', page, re.I)]
    return {"title": _strip(title), "published": date, "image": _meta(page, "og:image"),
            "text": text, "pdfs": [urljoin(url, u) for u in pdfs], "pdf_url": urljoin(url, pdfs[0]) if pdfs else None}


def collect_articles(src, h, get, store, since):
    """Palauttaa listan uusia artikkeleita: {id, url, title, published, image, text, pdf}."""
    seen = set(store.setdefault("seen_articles", []))
    out = []
    kind = src.get("type", "rss")
    if kind == "rss":
        root = ET.fromstring(get(src["url"]))
        for it in list(root.iter("item"))[: src.get("max_items", 15)]:
            url = (it.findtext("link") or "").strip()
            if not url or url in seen:
                continue
            body = it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or it.findtext("description") or ""
            out.append({"url": url, "title": _strip(it.findtext("title")), "published": h["parse_date"](it.findtext("pubDate")),
                        "text": _strip(re.sub(r"(?i)</p>", "\n", body)), "image": None})
    elif kind == "wp_json":
        for p in get_json_safe(h, src["url"]):
            url = p.get("link", "")
            if src.get("link_prefix") and not url.startswith(src["link_prefix"]):
                continue
            if url in seen:
                continue
            out.append({"url": url, "title": _strip(p.get("title", {}).get("rendered")),
                        "published": h["parse_date"](p.get("date_gmt", p.get("date", "")) + ("Z" if p.get("date_gmt") else "")),
                        "text": _strip(p.get("content", {}).get("rendered")), "image": None, "fetch_page": True})
    elif kind == "json_api":  # esim. Försvarsmaktenin uutisrajapinta
        data = get_json_safe(h, src["url"])
        for key in src.get("items_path", "results").split("."):
            data = data.get(key, []) if isinstance(data, dict) else data
        f = src.get("fields", {})
        for x in (data or [])[: src.get("max_items", 12)]:
            url = urljoin(src.get("base", src["url"]), x.get(f.get("url", "url"), ""))
            if not url or url in seen:
                continue
            out.append({"url": url, "title": _strip(x.get(f.get("title", "title"), "")),
                        "published": h["parse_date"](x.get(f.get("date", "date"))),
                        "text": _strip(x.get(f.get("summary", "summary"), "")), "image": None, "fetch_page": True})
    elif kind == "html_list":
        page = get(src["url"]).decode("utf-8", "replace")
        links = []
        for m in re.finditer(src["link_regex"], page):
            u = urljoin(src["url"], htmlmod.unescape(m.group(1)))
            if u not in links:
                links.append(u)
        for u in links[: src.get("max_items", 8)]:
            if u not in seen:
                out.append({"url": u, "fetch_page": True})
    words = [w.lower() for w in src.get("title_include", [])]
    res = []
    undated_ok = src.get("new_per_run", 3)  # päiväämättömistä syötteistä (esim. Re: Russia) otetaan uusimmat
    for a in out:
        if a.get("fetch_page") or len(a.get("text", "")) < 1500:
            try:
                info = _page_info(get, a["url"], h["parse_date"])
                for k in ("title", "published", "image"):
                    if not a.get(k) and info.get(k):
                        a[k] = info[k]
                if len(info["text"]) > len(a.get("text", "")):
                    a["text"] = info["text"] if not a.get("text") else a["text"] + "\n" + info["text"]
                if src.get("pdf") and info.get("pdfs"):
                    pref = src.get("pdf_prefer")  # esim. "memo": lyhyempi tiivistelmäversio, jos sellainen on
                    cand = [u for u in info["pdfs"] if pref and re.search(pref, u, re.I)] or info["pdfs"]
                    a["pdf_url"] = cand[0]
            except Exception:  # noqa: BLE001
                pass
        if not a.get("published"):
            if undated_ok > 0:
                a["published"] = h["now_utc"]()  # ei päiväystä: käytetään havaintohetkeä
                undated_ok -= 1
            else:
                store["seen_articles"].append(a["url"])
                continue
        if a["published"] < since:
            store["seen_articles"].append(a["url"])
            continue  # vanha: merkitty nähdyksi, ei tiivistetä
        if words and not any(re.search(r"(?<![\w])" + re.escape(w), (a.get("title") or "").lower()) for w in words):
            store["seen_articles"].append(a["url"])
            continue
        a["id"] = "art:" + hashlib.sha1(a["url"].encode()).hexdigest()[:16]
        res.append(a)
    store["seen_articles"] = store["seen_articles"][-800:]
    return res


def get_json_safe(h, url):
    try:
        return h["get_json"](url)
    except Exception:  # noqa: BLE001
        return []


def run_articles(cfg, store, h, models, gkey, minutes, log):
    get = h["get"]
    t0 = time.monotonic()
    done = {b["video_id"] for b in store["items"]}
    since = h["now_utc"]() - timedelta(days=cfg.get("lookback_days", 7))
    todo = []
    status = {}
    for src in cfg.get("articles", []):
        if src.get("enabled") is False:
            continue
        try:
            arts = collect_articles(src, h, get, store, since)
            new = [a for a in arts if a["id"] not in done]
            status[src["id"]] = {"ok": True, "new": len(new)}
        except Exception as ex:  # noqa: BLE001
            log(f"Artikkelit {src['id']}: {str(ex)[:200]}")
            status[src["id"]] = {"ok": False, "error": str(ex)[:200]}
            continue
        todo += [(src, a) for a in new]
    # Tiivistysaika lasketaan vasta keruun jälkeen (sivujen haku voi viedä minuutteja)
    deadline = time.monotonic() + minutes * 60
    store["article_status"] = {"at": h["iso"](h["now_utc"]()), "sources": status, "errors": [],
                               "collect_s": round(time.monotonic() - t0), "queued": len(todo)}
    if not todo:
        return True  # tila tallennetaan
    log(f"Artikkelit: {len(todo)} uutta")
    # Vuorotellen lähteittäin (uusin ensin), ettei yksi lähde vie koko ajoa
    todo.sort(key=lambda sa: sa[1]["published"], reverse=True)
    rank, cnt = {}, {}
    for i, (src, a) in enumerate(todo):
        cnt[src["id"]] = cnt.get(src["id"], 0) + 1
        rank[i] = (cnt[src["id"]], i)
    tries = store.setdefault("art_tries", {})
    todo = [todo[i] for i in sorted(rank, key=lambda i: (tries.get(todo[i][1]["id"], 0),) + rank[i])]
    for src, a in todo[: cfg.get("articles_per_run", 4)]:
        if deadline - time.monotonic() < 60:
            store["article_status"]["stopped"] = "aikaraja"
            break
        if a.get("pdf_url"):
            try:
                data = get(a["pdf_url"])
                if len(data) < 15 * 1024 * 1024:
                    a["pdf"] = data
            except Exception:  # noqa: BLE001
                pass
        if len(a.get("text", "")) < 300 and not a.get("pdf"):
            store["seen_articles"].append(a["url"])
            continue
        try:
            s, model = summarize_any(h["post_json"], gkey, models, a["url"], cfg.get("language", "fi"), log, deadline,
                                     article={"text": a.get("text"), "pdf": a.get("pdf"), "thinking": cfg.get("article_thinking")}, max_call=100)
            if not s["title"] or not s["lead"]:
                raise ValueError("tyhjä tiivistelmä")
        except Exception as ex:  # noqa: BLE001
            msg = str(ex)
            if "aikaraja" in msg:  # aika loppui: jatketaan seuraavassa ajossa
                store["article_status"]["stopped"] = "aikaraja"
                break
            log(f"Artikkeli epäonnistui {a['url']}: {msg[:200]}")
            store["article_status"]["errors"].append({"url": a["url"], "error": msg[:200]})
            if any(t in msg for t in TRANSIENT):  # ruuhka/hidas vastaus: siirretään jonon perälle
                tries[a["id"]] = tries.get(a["id"], 0) + 1
                if tries[a["id"]] >= 4:  # jatkuvasti liian hidas: ohitetaan
                    store["seen_articles"].append(a["url"])
                continue
            n = _fails(store["failed"].get(a["id"])) + 1
            store["failed"][a["id"]] = n
            if n >= 2:  # ei jäädä jumiin samaan artikkeliin
                store["seen_articles"].append(a["url"])
            continue
        for x in s["sections"]:
            x["start"] = None
        store["seen_articles"].append(a["url"])
        store["items"].append({
            "video_id": a["id"], "kind": "article", "url": a["url"], "channel": src["name"], "channel_id": "src:" + src["id"],
            "video_title": a.get("title", ""), "image": a.get("image"), "published": h["iso"](a["published"]),
            "duration": 0, "lang": cfg.get("language", "fi"), "model": model, "topic": src.get("topic", ""),
            "source_pdf": bool(a.get("pdf")), "created_at": h["iso"](h["now_utc"]()), **s,
        })
        log(f"Artikkeli tiivistetty: {a.get('title', '')[:60]}")
    return True  # tila ja nähdyt tallennetaan aina


# ---------- Podcastit (ääni Geminin Files API:n kautta) ----------

def _gemini_upload(key, data, mime, name, timeout=300):
    """Lataa tiedoston Geminin Files API:in (resumable) ja palauttaa {name, uri, mime}."""
    import urllib.request
    start = urllib.request.Request(
        "https://generativelanguage.googleapis.com/upload/v1beta/files",
        data=json.dumps({"file": {"display_name": name[:100]}}).encode(), method="POST",
        headers={"x-goog-api-key": key, "X-Goog-Upload-Protocol": "resumable", "X-Goog-Upload-Command": "start",
                 "X-Goog-Upload-Header-Content-Length": str(len(data)), "X-Goog-Upload-Header-Content-Type": mime,
                 "Content-Type": "application/json"})
    with urllib.request.urlopen(start, timeout=60) as r:
        up = r.headers.get("X-Goog-Upload-URL")
    if not up:
        raise RuntimeError("Files API ei palauttanut latausosoitetta")
    req = urllib.request.Request(up, data=data, method="POST", headers={
        "Content-Length": str(len(data)), "X-Goog-Upload-Offset": "0", "X-Goog-Upload-Command": "upload, finalize"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        f = json.loads(r.read())["file"]
    for _ in range(30):  # odotetaan käsittelyä (ääni on yleensä heti valmis)
        if f.get("state", "ACTIVE") == "ACTIVE":
            break
        if f.get("state") == "FAILED":
            raise RuntimeError("Files API: käsittely epäonnistui")
        time.sleep(3)
        g = urllib.request.Request(GEMINI + f["name"], headers={"x-goog-api-key": key})
        with urllib.request.urlopen(g, timeout=30) as r:
            f = json.loads(r.read())
    return {"name": f["name"], "uri": f["uri"], "mime": f.get("mimeType", mime)}


def _gemini_delete(key, name):
    import urllib.request
    try:
        urllib.request.urlopen(urllib.request.Request(GEMINI + name, method="DELETE", headers={"x-goog-api-key": key}), timeout=20)
    except Exception:  # noqa: BLE001
        pass  # tiedosto poistuu joka tapauksessa 48 tunnissa


def _dur(s):
    p = [int(x) for x in re.findall(r"\d+", s or "")]
    if not p:
        return 0
    while len(p) < 3:
        p.insert(0, 0)
    return p[-3] * 3600 + p[-2] * 60 + p[-1]


def collect_podcasts(cfg, store, h, since_default):
    done = {b["video_id"] for b in store["items"]}
    out = []
    for pc in cfg.get("podcasts", []):
        if pc.get("enabled") is False:
            continue
        since = h["now_utc"]() - timedelta(days=pc.get("lookback_days", since_default))
        root = ET.fromstring(h["get"](pc["rss"], timeout=40))
        ns = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
        ch_img = (root.find(f"channel/{ns}image").get("href") if root.find(f"channel/{ns}image") is not None else None)
        for it in list(root.iter("item"))[: pc.get("max_items", 6)]:
            enc = it.find("enclosure")
            guid = (it.findtext("guid") or (enc.get("url") if enc is not None else "")).strip()
            vid = "pod:" + hashlib.sha1(guid.encode()).hexdigest()[:16]
            pub = h["parse_date"](it.findtext("pubDate"))
            dur = _dur(it.findtext(f"{ns}duration"))
            if enc is None or vid in done or not pub or pub < since or _fails(store["failed"].get(vid)) >= 3:
                continue
            if pc.get("max_minutes") and dur > pc["max_minutes"] * 60:
                continue
            img = it.find(f"{ns}image")
            out.append((pc, {"id": vid, "title": _strip(it.findtext("title")), "url": (it.findtext("link") or "").strip() or pc.get("site", ""),
                             "audio": enc.get("url"), "mime": enc.get("type") or "audio/mpeg", "bytes": int(enc.get("length") or 0),
                             "published": pub, "duration": dur, "image": img.get("href") if img is not None else ch_img}))
    return out


def _fails(f):
    return f if isinstance(f, int) else (f or {}).get("n", 0)


def run(cfg, root, helpers, log):
    """helpers: get_json, post_json, fetch_youtube_api, yt_video_details, now_utc, iso, parse_date."""
    gkey = os.environ.get("GEMINI_API_KEY", "").strip()
    ykey = os.environ.get("YT_API_KEY", "").strip()
    path = os.path.join(root, "data", "briefs.json")
    store = {"items": [], "failed": {}}
    if os.path.exists(path):
        try:
            store = json.load(open(path, encoding="utf-8"))
        except ValueError:
            pass
    store.setdefault("items", [])
    store.setdefault("failed", {})
    if not store.get("_art_fail_reset"):  # kertaluonteinen siivous
        store["failed"] = {k: v for k, v in store["failed"].items() if not k.startswith("art:")}
        store["_art_fail_reset"] = 1
    if not gkey or not ykey or not cfg.get("channels"):
        if not gkey:
            log("Sähkeet: GEMINI_API_KEY puuttuu, ohitetaan")
        return store, path, False

    # Aihe määräytyy kanavan nykyisen asetuksen mukaan (kanavan voi siirtää aiheesta toiseen)
    topic_of = {c["channel_id"]: c.get("topic", "") for c in cfg.get("channels", [])}
    topic_of.update({"src:" + a["id"]: a.get("topic", "") for a in cfg.get("articles", [])})
    topic_of.update({"pod:" + p["id"]: p.get("topic", "") for p in cfg.get("podcasts", [])})
    for b in store["items"]:
        if b.get("channel_id") in topic_of:
            b["topic"] = topic_of[b["channel_id"]]

    h = helpers
    done = {b["video_id"] for b in store["items"]}
    since = h["now_utc"]() - timedelta(days=cfg.get("lookback_days", 30))
    todo = []
    for ch in cfg["channels"]:
        if ch.get("enabled") is False:
            continue
        try:
            vids = h["fetch_youtube_api"]({"channel_id": ch["channel_id"], "id": ch["id"]}, ykey)
        except Exception as ex:  # noqa: BLE001
            log(f"Sähkeet {ch['id']}: {ex}")
            continue
        ch_since = h["now_utc"]() - timedelta(days=ch["lookback_days"]) if ch.get("lookback_days") else since
        new = [v for v in vids if v["media"] not in done and v["published"] and v["published"] >= ch_since
               and _fails(store["failed"].get(v["media"])) < 3]
        if not new:
            continue
        words = [w.lower() for w in ch.get("title_include", [])]
        if words:  # otsikossa pitää olla jokin sanoista (sanan alku, isot/pienet kirjaimet samantekeviä)
            new = [v for v in new if any(re.search(r"(?<![\w])" + re.escape(w), v["title"].lower()) for w in words)]
        if not new:
            continue
        det = h["yt_video_details"]([v["media"] for v in new], ykey)
        for v in new:
            d = det.get(v["media"], {})
            if d.get("live") or not d.get("duration") or d["duration"] < ch.get("min_minutes", 10) * 60:
                continue
            if ch.get("max_minutes") and d["duration"] > ch["max_minutes"] * 60:
                continue
            v["duration"] = d["duration"]
            todo.append((ch, v))
    deadline = time.monotonic() + cfg.get("time_budget_minutes", 9) * 60
    models_cache = []

    def models():
        if not models_cache:
            models_cache.extend(pick_models(h["get_json"], gkey, cfg.get("model", "auto")))
        return models_cache

    art_changed = False
    if cfg.get("articles"):
        try:
            art_changed = run_articles(cfg, store, h, models(), gkey, cfg.get("articles_time_minutes", 4), log)
        except Exception as ex:  # noqa: BLE001
            log(f"Artikkelit epäonnistui: {str(ex)[:200]}")
    if cfg.get("podcasts"):
        try:
            for pc, ep in collect_podcasts(cfg, store, h, cfg.get("lookback_days", 7)):
                todo.append((pc, {**ep, "media": ep["id"], "kind": "podcast"}))
        except Exception as ex:  # noqa: BLE001
            log(f"Podcastit: {str(ex)[:200]}")
    if not todo:
        store["items"].sort(key=lambda b: b.get("published") or "", reverse=True)
        return store, path, art_changed

    # Päiväbudjetti: ilmainen kiintiö on 8 h YouTube-videota vuorokaudessa
    today = h["iso"](h["now_utc"]())[:10]
    used = sum(b.get("duration", 0) for b in store["items"] if (b.get("created_at") or "").startswith(today))
    budget = cfg.get("daily_minutes", 450) * 60
    if used >= budget:
        log(f"Sähkeet: päiväbudjetti täynnä ({used // 60} min), jatketaan huomenna")
        return store, path, art_changed

    models = models()
    log(f"Sähkeet: {len(todo)} uutta jaksoa, mallit {', '.join(models)}")
    changed = art_changed
    todo.sort(key=lambda cv: cv[1]["published"], reverse=True)  # uusin ensin
    for ch, v in todo[: cfg.get("max_per_run", 2)]:
        if deadline - time.monotonic() < 120:
            log("Sähkeet: ajon aikaraja täynnä, loput seuraavalla ajolla")
            break
        if used + v["duration"] > budget:
            log(f"Sähkeet: '{v['title'][:50]}' ei mahdu päivän budjettiin, jatketaan huomenna")
            continue
        upl = None
        try:
            if v.get("kind") == "podcast":
                data = h["get"](v["audio"], timeout=180)
                if len(data) > 300 * 1024 * 1024:
                    raise ValueError("äänitiedosto liian suuri")
                upl = _gemini_upload(gkey, data, v["mime"], v["title"])
                s, model = summarize_any(h["post_json"], gkey, models, v["url"], cfg.get("language", "fi"), log, deadline,
                                         audio=upl)
                for x in s["sections"]:
                    x["start"] = None
            else:
                s, model = summarize_any(h["post_json"], gkey, models, v["url"], cfg.get("language", "fi"), log, deadline)
            if not s["title"] or not s["lead"]:
                raise ValueError("tyhjä tiivistelmä")
        except Exception as ex:  # noqa: BLE001
            if upl:
                _gemini_delete(gkey, upl["name"])
            msg = str(ex)[:300]
            f = store["failed"].get(v["media"], {})
            f = {"n": f, "error": ""} if isinstance(f, int) else f
            if not any(t in msg for t in TRANSIENT):
                f["n"] = f.get("n", 0) + 1  # ruuhka ei kuluta yrityksiä
            f["error"] = msg
            f["at"] = h["iso"](h["now_utc"]())
            store["failed"][v["media"]] = f
            log(f"Sähkeet: {v['media']} epäonnistui: {msg}")
            changed = True
            continue
        if upl:
            _gemini_delete(gkey, upl["name"])
        store["items"].append({
            "video_id": v["media"], "url": v["url"], "channel": ch["name"], "channel_id": ch.get("channel_id") or "pod:" + ch["id"],
            "video_title": v["title"], "image": v["image"], "published": h["iso"](v["published"]),
            "duration": v["duration"], "lang": cfg.get("language", "fi"), "model": model,
            "topic": ch.get("topic", ""), **({"kind": "podcast", "audio": v["audio"]} if v.get("kind") == "podcast" else {}),
            "created_at": h["iso"](h["now_utc"]()), **s,
        })
        store["failed"].pop(v["media"], None)
        used += v["duration"]
        changed = True
        log(f"Sähkeet: tiivistetty '{v['title'][:60]}'")
    store["items"].sort(key=lambda b: b.get("published") or "", reverse=True)
    store["items"] = store["items"][: cfg.get("keep", 80)]
    return store, path, changed
