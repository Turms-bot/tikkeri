#!/usr/bin/env python3
"""Tikkeri: hakee podcast- ja YouTube-syötteet ja kirjoittaa data/feed.json.

Ajetaan GitHub Actionsissa tunnin välein. Ei ulkoisia kirjastoja.
Valinnainen ympäristömuuttuja YT_API_KEY:
  - hakee YouTube-videoiden kestot (min_minutes-suodatin)
  - tekee Löydöt-haun (discover-asetukset sources.json:ssa)
"""
import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from companies import C as COMPANIES  # noqa: E402

_CO_RE = [(n, re.compile(r"(?<![\wÅÄÖåäö])(?:" + rx + ")")) for n, rx in COMPANIES]
# Sanat, jotka viittaavat yksittäisen yhtiön käsittelyyn
_CO_HINT = re.compile(
    r"(?i)\bQ[1-4]\b|osavuosi|tulosraport|tuloskatsaus|tulosjulkist|\btulos(?:\b|ta\b|ten)|toimitusjohtaj|\bCEO\b|\bCFO\b|"
    r"\bCMD\b|pääomamarkkinapäiv|sijoittajatapaami|yhtiöesittely|yhtiökatsaus|osakeanti|listautu|\bIPO\b|"
    r"analyysi|\bosake\b|osakkeen\b|osakkeesta\b|arvonmääritys|\bostaa\b|\bostan\b|ostosuositus|tavoitehinta|sijoituskohteena|arvostus|omistajille|osakkeenomistaj|yritysosto|ostotarjou|earnings|valuation|\bshares\b|\bstock\b|numbers")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = os.path.join(ROOT, "sources.json")
OUT = os.path.join(ROOT, "data", "feed.json")
UA = "Mozilla/5.0 (Tikkeri feed reader; +https://github.com)"
MAX_AGE_DAYS = 30
DEFAULT_MAX_ITEMS = 10
YT_API = "https://www.googleapis.com/youtube/v3/"

NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
    "itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd",
    "content": "http://purl.org/rss/1.0/modules/content/",
}


def now_utc():
    return datetime.now(timezone.utc)


def get(url, timeout=25, tries=3):
    """Hakee URLin; yrittää uudelleen tilapäisissä virheissä (429/5xx, aikakatkaisu)."""
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "fi,en;q=0.8"})
    for n in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as ex:
            if ex.code not in (429, 500, 502, 503, 504) or n == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if n == tries - 1:
                raise
        time.sleep(3 * (n + 1))


def get_json(url):
    return json.loads(get(url).decode("utf-8"))


def post_json(url, body, headers=None, timeout=300):
    """POST JSON ja palauta JSON (Gemini). Virheen runko näytetään lokissa."""
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as ex:
        raise RuntimeError(f"HTTP {ex.code}: {ex.read().decode('utf-8', 'replace')[:400]}") from None


def clean_text(s, limit=280):
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"<[^>]+>", " ", s)  # syötteessä entiteetteinä olleet tagit (&lt;p&gt;)
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= limit else s[: limit - 1].rstrip() + "…"


def raw_text(s):
    """Kuvaus rivinvaihdot säilyttäen (vakiotekstin tunnistusta varten)."""
    if not s:
        return ""
    s = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</div>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    lines = [re.sub(r"[ \t\u00a0]+", " ", ln).strip() for ln in s.split("\n")]
    return "\n".join(ln for ln in lines if ln)


def strip_boilerplate(items):
    """Poistaa kuvauksista rivit, jotka toistuvat useimmissa saman lähteen jaksoissa
    (esim. "Asiastudio – politiikka, talous ja yhteiskunta"), etteivät ne vaikuta suodatukseen."""
    if len(items) < 3:
        return
    count = {}
    for it in items:
        for ln in set(it["desc_raw"].split("\n")):
            count[ln] = count.get(ln, 0) + 1
    common = {ln for ln, c in count.items() if c >= max(3, len(items) * 0.4)}
    for it in items:
        it["desc_raw"] = "\n".join(ln for ln in it["desc_raw"].split("\n") if ln not in common)


def classify(title, desc, forced=None, source=""):
    """Palauttaa (kategoria, yhtiöt). kategoria: 'yhtio' tai 'yleinen'."""
    t = title or ""
    found = []
    for name, rx in _CO_RE:
        if source and rx.search(source):
            continue  # julkaisijan oma nimi (esim. Nordea Sijoituspodi) ei tee jaksosta yhtiöjaksoa
        m = rx.search(t)
        if m and name not in found:
            found.append((name, m.start()))
    names = [n for n, _ in found]
    if forced in ("yleinen", "yhtio"):
        return forced, names[:3]
    if not found or len(found) > 2:
        return "yleinen", names[:3]
    first = min(p for _, p in found)
    # sanoja ennen yhtiön nimeä laskettuna otsikon osan alusta (| – : erottavat osat)
    seg_start = max([t.rfind(sep, 0, first) + len(sep) for sep in (" | ", " – ", " - ", ": ", ". ", "? ")] + [0])
    words_before = len(t[seg_start:first].split())
    if len(found) == 1 and words_before <= 2:
        return "yhtio", names
    # "Merus Powerin Kari Tuomala" -tyyppinen vieras: yhtiön nimi genetiivissä + etu- ja sukunimi
    for name, p in found:
        rx = dict(_CO_RE)[name]
        m = rx.match(t, p)
        if m and re.match(r"(?::?n|in|en|,)\s+[A-ZÅÄÖ][a-zåäö]+\s+[A-ZÅÄÖ][a-zåäö]+", t[m.end():]):
            return "yhtio", names
    if _CO_HINT.search(t):
        return "yhtio", names
    return "yleinen", names


def parse_date(s):
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", s.replace("Z", "+00:00")))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc)


def parse_duration(s):
    """itunes:duration (SS, MM:SS, HH:MM:SS) tai ISO 8601 (PT1H2M3S) -> sekunnit."""
    if not s:
        return None
    s = s.strip()
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s)
    if m and s.startswith("P"):
        h, mi, se = (int(x or 0) for x in m.groups())
        return h * 3600 + mi * 60 + se
    if re.fullmatch(r"[\d:]+", s):
        parts = [int(p) for p in s.split(":")]
        sec = 0
        for p in parts:
            sec = sec * 60 + p
        return sec
    return None


def keyword_match(text, stems):
    t = text.lower()
    for st in stems:
        if re.search(r"(?<![\wåäö])" + re.escape(st.lower()), t):
            return True
    return False


# ---------- Podcastit ----------

def fetch_podcast(src):
    root = ET.fromstring(get(src["rss"]))
    ch = root.find("channel")
    if ch is None:
        return []
    ch_img = None
    im = ch.find("itunes:image", NS)
    if im is not None:
        ch_img = im.get("href")
    if not ch_img:
        ch_img = ch.findtext("image/url")
    items = []
    for it in ch.findall("item"):
        enc = it.find("enclosure")
        if enc is None or not enc.get("url"):
            continue
        img = it.find("itunes:image", NS)
        desc = (it.findtext("content:encoded", namespaces=NS) or it.findtext("description")
                or it.findtext("itunes:summary", namespaces=NS) or "")
        guid = it.findtext("guid") or enc.get("url")
        items.append({
            "id": src["id"] + ":" + re.sub(r"\W+", "", guid)[-40:],
            "kind": "audio",
            "title": clean_text(it.findtext("title"), 200),
            "url": it.findtext("link") or enc.get("url"),
            "media": enc.get("url"),
            "image": (img.get("href") if img is not None else None) or ch_img,
            "published": parse_date(it.findtext("pubDate")),
            "duration": parse_duration(it.findtext("itunes:duration", namespaces=NS)),
            "desc": clean_text(desc),
            "desc_raw": raw_text(desc),
        })
    return items


# ---------- YouTube ----------

def fetch_youtube_api(src, key):
    """Kanavan uusimmat videot YouTube Data API:lla (1 kiintiöyksikkö). Ei esty kuten RSS."""
    pl = "UU" + src["channel_id"][2:]
    q = urllib.parse.urlencode({"part": "snippet", "playlistId": pl, "maxResults": 20, "key": key})
    data = get_json(YT_API + "playlistItems?" + q)
    items = []
    for r in data.get("items", []):
        sn = r.get("snippet", {})
        vid = sn.get("resourceId", {}).get("videoId")
        if not vid or sn.get("title") in ("Private video", "Deleted video"):
            continue
        th = sn.get("thumbnails", {})
        desc = sn.get("description") or ""
        items.append({
            "id": "yt:" + vid, "kind": "video",
            "title": clean_text(sn.get("title"), 200),
            "url": "https://www.youtube.com/watch?v=" + vid, "media": vid,
            "image": (th.get("high") or th.get("medium") or th.get("default") or {}).get("url")
                     or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "published": parse_date(sn.get("publishedAt")), "duration": None,
            "desc": clean_text(desc), "desc_raw": raw_text(desc.replace("\n", "<br>")),
        })
    return items


def fetch_youtube(src):
    url = "https://www.youtube.com/feeds/videos.xml?channel_id=" + src["channel_id"]
    root = ET.fromstring(get(url))
    items = []
    for e in root.findall("atom:entry", NS):
        vid = e.findtext("yt:videoId", namespaces=NS)
        link = e.find("atom:link", NS)
        href = link.get("href") if link is not None else ""
        if not vid or "/shorts/" in href:
            continue
        grp = e.find("media:group", NS)
        desc = grp.findtext("media:description", namespaces=NS) if grp is not None else ""
        thumb = None
        if grp is not None and grp.find("media:thumbnail", NS) is not None:
            thumb = grp.find("media:thumbnail", NS).get("url")
        items.append({
            "id": "yt:" + vid,
            "kind": "video",
            "title": clean_text(e.findtext("atom:title", namespaces=NS), 200),
            "url": "https://www.youtube.com/watch?v=" + vid,
            "media": vid,
            "image": thumb or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "published": parse_date(e.findtext("atom:published", namespaces=NS)),
            "duration": None,
            "desc": clean_text(desc),
            "desc_raw": raw_text(desc),
        })
    return items


def yt_video_details(ids, key):
    """Palauttaa {videoId: {duration, live, lang}}; 1 kiintiöyksikkö / 50 videota."""
    out = {}
    ids = list(dict.fromkeys(ids))
    for i in range(0, len(ids), 50):
        q = urllib.parse.urlencode({
            "part": "contentDetails,snippet,liveStreamingDetails",
            "id": ",".join(ids[i:i + 50]), "key": key,
        })
        data = get_json(YT_API + "videos?" + q)
        for v in data.get("items", []):
            sn = v.get("snippet", {})
            out[v["id"]] = {
                "duration": parse_duration(v.get("contentDetails", {}).get("duration")),
                "live": sn.get("liveBroadcastContent") in ("live", "upcoming"),
                "lang": (sn.get("defaultAudioLanguage") or sn.get("defaultLanguage") or "").lower(),
                "channel_id": sn.get("channelId"),
                "channel": sn.get("channelTitle"),
            }
    return out


# ---------- Löydöt ----------

def discover(cfg, followed_channels, key, log):
    since = (now_utc() - timedelta(hours=cfg.get("lookback_hours", 72))).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = {}
    for q in cfg["queries"]:
        params = urllib.parse.urlencode({
            "part": "snippet", "q": q, "type": "video", "relevanceLanguage": "fi",
            "regionCode": "FI", "publishedAfter": since, "order": "date",
            "maxResults": cfg.get("max_results", 25), "key": key,
        })
        try:
            data = get_json(YT_API + "search?" + params)
        except Exception as ex:  # noqa: BLE001
            log(f"  Löydöt-haku '{q}' epäonnistui: {ex}")
            continue
        for r in data.get("items", []):
            vid = r["id"].get("videoId")
            if vid and vid not in found:
                found[vid] = {"snippet": r["snippet"], "hit": q}
    if not found:
        return [], []

    det = yt_video_details(list(found), key)
    ch_ids = list({d["channel_id"] for d in det.values() if d.get("channel_id")})
    subs = {}
    for i in range(0, len(ch_ids), 50):
        q = urllib.parse.urlencode({"part": "statistics", "id": ",".join(ch_ids[i:i + 50]), "key": key})
        for c in get_json(YT_API + "channels?" + q).get("items", []):
            st = c.get("statistics", {})
            subs[c["id"]] = None if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0))

    block_words = [w.lower() for w in cfg.get("block_words", [])]
    block_ch = set(cfg.get("block_channels", []))
    keep, cut = [], []
    for vid, f in found.items():
        sn, d = f["snippet"], det.get(vid, {})
        title = clean_text(sn.get("title"), 200)
        ch_id = sn.get("channelId")
        text = (title + " " + (sn.get("description") or "")).lower()
        reason = None
        bw = [w for w in block_words if w in text]
        if ch_id in followed_channels:
            continue  # on jo pääsyötteessä
        if ch_id in block_ch:
            reason = "Estetty kanava"
        elif bw:
            reason = "Estosana: " + ", ".join(bw[:2])
        elif d.get("live"):
            reason = "Live-lähetys"
        elif d.get("duration") is not None and d["duration"] < 70:
            reason = "Shorts"
        elif d.get("duration") is not None and d["duration"] < cfg.get("min_minutes", 8) * 60:
            reason = f"Alle {cfg.get('min_minutes', 8)} min"
        elif d.get("lang") and not d["lang"].startswith("fi"):
            reason = "Kieli: " + d["lang"]
        elif subs.get(ch_id) is not None and subs[ch_id] < cfg.get("min_subscribers", 1000):
            reason = f"Alle {cfg.get('min_subscribers', 1000)} tilaajaa"
        if reason:
            cut.append({"title": title, "channel": sn.get("channelTitle"), "why": reason})
            continue
        thumbs = sn.get("thumbnails", {})
        keep.append({
            "id": "yt:" + vid, "kind": "video", "lang": "fi",
            "source": sn.get("channelTitle"), "source_id": "disc:" + ch_id, "channel_id": ch_id,
            "subs": subs.get(ch_id), "hit": f["hit"], "title": title,
            "url": "https://www.youtube.com/watch?v=" + vid, "media": vid,
            "image": (thumbs.get("high") or thumbs.get("medium") or {}).get("url"),
            "published": parse_date(sn.get("publishedAt")), "duration": d.get("duration"),
            "desc": clean_text(sn.get("description")),
        })
        keep[-1]["cat"], keep[-1]["companies"] = classify(title, "")
    keep.sort(key=lambda x: x["published"] or now_utc(), reverse=True)
    return keep, cut


# ---------- Uutiset ----------

def _feed_rows(f):
    """Palauttaa syötteen rivit (otsikko, linkki, päivä, kuvaus). Tukee RSS:ää,
    JSON-rajapintaa (json_api) ja listasivua säännöllisellä lausekkeella (html_items)."""
    from urllib.parse import urljoin
    import html as htmlmod
    if f.get("json_api"):
        j = f["json_api"]
        data = get_json(j["url"])
        for key in j.get("items_path", "results").split("."):
            data = data.get(key, []) if isinstance(data, dict) else data
        fl = j.get("fields", {})
        return [(x.get(fl.get("title", "title")), urljoin(j["url"], x.get(fl.get("url", "url"), "")),
                 x.get(fl.get("date", "date")), x.get(fl.get("summary", "summary"), "")) for x in data or []]
    if f.get("html_items"):
        h = f["html_items"]
        page = get(h["url"]).decode("utf-8", "replace")
        out = []
        for m in re.finditer(h["regex"], page, re.S):
            g = m.groupdict()
            out.append((htmlmod.unescape(re.sub(r"<[^>]+>", " ", g.get("title") or "")), urljoin(h["url"], htmlmod.unescape(g.get("url") or "")),
                        g.get("date"), htmlmod.unescape(re.sub(r"<[^>]+>", " ", g.get("summary") or ""))))
        return out
    root = ET.fromstring(get(f["rss"]))
    return [(it.findtext("title"), it.findtext("link"),
             it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date"), it.findtext("description"))
            for it in root.iter("item")]


def translate_official(items, prev, cfg, log):
    """Kääntää muunkieliset (esim. ruotsinkieliset) tiedotteet suomeksi Geminillä.
    Käännökset otetaan talteen, joten sama tiedote käännetään vain kerran."""
    cache = {p["url"]: p for p in prev if p.get("title_orig")}
    todo = []
    for it in items:
        if it.get("lang", "fi") == "fi":
            continue
        c = cache.get(it["url"])
        if c and c["title_orig"] == it["title"]:
            it.update(title_orig=c["title_orig"], summary_orig=c.get("summary_orig", ""),
                      title=c["title"], summary=c.get("summary", ""), translated=c.get("translated"))
        else:
            todo.append(it)
    gkey = os.environ.get("GEMINI_API_KEY", "").strip()
    if not todo or not gkey:
        return items
    try:
        import briefs
        models = briefs.pick_models(get_json, gkey, cfg.get("briefs", {}).get("model", "auto"))
        res = briefs.translate_fi(post_json, gkey, models, [{"title": t["title"], "summary": t.get("summary", "")} for t in todo], log)
        for it, tr in zip(todo, res):
            if tr and tr.get("title"):
                it.update(title_orig=it["title"], summary_orig=it.get("summary", ""), translated=it["lang"],
                          title=clean_text(tr["title"], 220), summary=clean_text(tr.get("summary", ""), 300))
        log(f"Tiedotteet: käännetty {sum(1 for t in todo if t.get('title_orig'))}/{len(todo)}")
    except Exception as ex:  # noqa: BLE001
        log(f"Tiedotteiden käännös epäonnistui (yritetään seuraavalla kerralla): {str(ex)[:200]}")
    return items


def fetch_news(cfg, log, sets=None):
    """Talousuutiset: otsikko, lyhyt tiivistelmä syötteestä ja linkki alkuperäiseen."""
    cutoff = now_utc() - timedelta(hours=cfg.get("max_hours", 36))
    out, status = [], []
    for f in cfg.get("feeds", []):
        if f.get("enabled") is False:
            continue
        try:
            rows = _feed_rows(f)
        except Exception as ex:  # noqa: BLE001
            log(f"Uutiset {f['id']}: {ex}")
            status.append({"id": f["id"], "ok": False, "error": str(ex)[:200]})
            continue
        gnews = "news.google.com" in f.get("rss", "")
        inc = f.get("include")
        stems = (sets or {}).get(inc, inc) if isinstance(inc, str) else inc
        n = 0
        for raw_title, link, raw_date, raw_desc in rows:
            title = clean_text(raw_title, 220)
            if gnews:  # Google News lisää otsikon perään " - Lehden nimi"
                title = re.sub(r"\s+[-–]\s+[^-–]{2,40}$", "", title)
            link = (link or "").strip()
            pub = parse_date(raw_date)
            if not title or not link.startswith("http") or (pub and pub < cutoff):
                continue
            summ = "" if gnews else clean_text(raw_desc, 300)
            cat = title.split(" | ")[0].strip().lower() if " | " in title else ""
            if cat and cat in [c.lower() for c in f.get("exclude_categories", [])]:
                continue
            cat_ok = cat and cat in [c.lower() for c in f.get("categories", [])]
            if stems and not cat_ok and not keyword_match(title + " " + summ, stems):
                continue
            exc = f.get("exclude")
            exc = (sets or {}).get(exc, exc) if isinstance(exc, str) else exc
            if exc and keyword_match(title, exc):
                continue
            if summ.lower().startswith(title.lower()[:40]):
                summ = ""
            out.append({"title": title, "summary": summ, "url": link, "source": f["name"],
                        "lang": f["lang"], "published": iso(pub) if pub else None})
            n += 1
            if n >= cfg.get("per_source", 12):
                break
        status.append({"id": f["id"], "ok": True, "count": n})
    seen, uniq = set(), []
    for x in sorted(out, key=lambda x: x["published"] or "", reverse=True):
        k = re.sub(r"[^\wåäö]+", "", x["title"].lower())[:60]
        if k in seen:
            continue
        seen.add(k)
        uniq.append(x)
    return uniq[: cfg.get("max_items", 60)], status


# ---------- Tuplat ----------

def _norm_title(t):
    t = t.lower()
    t = t.split(" | ")[0]
    t = re.sub(r"^(?:#\d+\s*|pilotti\s*[-–:]\s*)+", "", t)
    return re.sub(r"[^\wåäö]+", "", t)


def dedupe(items):
    """Sama jakso sekä podcastina että YouTubessa -> pidetään podcast, video liitetään siihen."""
    out = []
    for it in sorted(items, key=lambda x: x["kind"] != "audio"):  # podcastit ensin
        n = _norm_title(it["title"])
        dup = None
        if len(n) >= 15:
            for o in out:
                if o["lang"] != it["lang"]:
                    continue
                on = _norm_title(o["title"])
                same = n == on or (min(len(n), len(on)) >= 20 and (n in on or on in n))
                if same and abs((parse_date(o.get("published")) or now_utc()) - (parse_date(it.get("published")) or now_utc())) < timedelta(days=4):
                    dup = o
                    break
        if dup is None:
            out.append(it)
        elif it["kind"] == "video" and dup["kind"] == "audio" and not dup.get("video"):
            dup["video"] = it["media"]
    return out


# ---------- Pääohjelma ----------

def iso(d):
    return d.strftime("%Y-%m-%dT%H:%M:%SZ") if d else None


STICKY_RUNS = 26  # noin kaksi päivää päiväajoja (13 ajoa/vrk)


def main():
    cfg = json.load(open(SOURCES, encoding="utf-8"))
    sets = cfg.get("keyword_sets", {})
    key = os.environ.get("YT_API_KEY", "").strip()
    log = lambda m: print(m, file=sys.stderr)  # noqa: E731
    cutoff = now_utc() - timedelta(days=MAX_AGE_DAYS)

    prev = {}
    if os.path.exists(OUT):
        try:
            prev = json.load(open(OUT, encoding="utf-8"))
        except ValueError:
            prev = {}
    prev_items = {}
    for it in prev.get("items", []):
        prev_items.setdefault(it.get("source_id"), []).append(it)

    items, status = [], []
    for src in cfg["sources"]:
        if src.get("enabled") is False:
            continue
        try:
            if src["type"] == "youtube":
                got = None
                if key:
                    try:
                        got = fetch_youtube_api(src, key)
                    except Exception as ex:  # noqa: BLE001
                        log(f"  API epäonnistui {src['id']}: {ex}, kokeillaan RSS:ää")
                if got is None:
                    got = fetch_youtube(src)
            else:
                got = fetch_podcast(src)
            ok = True
        except Exception as ex:  # noqa: BLE001
            log(f"VIRHE {src['id']}: {ex}")
            status.append({"id": src["id"], "ok": False, "error": str(ex)[:200]})
            # pidä edelliset jaksot näkyvissä, mutta luokittele ja suodata ne nykyisillä säännöillä
            inc = src.get("include")
            stems = sets.get(inc, inc) if isinstance(inc, str) else inc
            for it in prev_items.get(src["id"], []):
                text = it["title"] if src.get("match") == "title" else it["title"] + " " + it.get("desc", "")
                if stems and not keyword_match(text, stems):
                    continue
                it["cat"], it["companies"] = classify(it["title"], "", src.get("category"), src.get("name", ""))
                it["source"] = src["name"]
                items.append(it)
            continue
        inc = src.get("include")
        stems = sets.get(inc, inc) if isinstance(inc, str) else inc
        exc = src.get("exclude") or []
        tinc = [w.lower() for w in src.get("title_include") or []]
        strip_boilerplate(got)
        sel = []
        for it in got:
            raw = it.pop("desc_raw", "")
            src_cutoff = now_utc() - timedelta(days=src.get("max_age_days", MAX_AGE_DAYS))
            if it["published"] and it["published"] < src_cutoff:
                continue
            text = it["title"] if src.get("match") == "title" else it["title"] + "\n" + raw
            if tinc and not any(w in it["title"].lower() for w in tinc):
                continue
            if stems and not keyword_match(text, stems):
                continue
            if exc and keyword_match(text, exc):
                continue
            cat, cos = classify(it["title"], raw, src.get("category"), src.get("name", ""))
            it.update({"source": src["name"], "source_id": src["id"], "lang": src["lang"],
                       "cat": cat, "companies": cos})
            sel.append(it)
        # Syötteiden välimuistit (esim. Anchor/Spotify) palauttavat välillä vanhentuneen version, jolloin
        # juuri ilmestynyt jakso katoaa hetkeksi. Pidetään edellisellä kerralla näkynyt jakso mukana,
        # vaikka se puuttuisi tästä hausta, kunnes se on puuttunut noin kaksi päivää peräkkäin.
        ids = {it["id"] for it in sel}
        oldest = min((it["published"] for it in sel if it["published"]), default=None)
        for it in prev_items.get(src["id"], []):
            pub = parse_date(it.get("published"))
            if it["id"] in ids or not oldest or not pub or pub < oldest:
                continue
            miss = it.get("missing_runs", 0) + 1
            if miss > STICKY_RUNS:
                continue
            it = dict(it, published=pub, missing_runs=miss)
            it["cat"], it["companies"] = classify(it["title"], "", src.get("category"), src.get("name", ""))
            it["source"] = src["name"]
            sel.append(it)
            log(f"  {src['id']}: pidetään '{it['title'][:50]}' (puuttui syötteestä {miss}. kerran)")
        sel.sort(key=lambda x: x["published"] or cutoff, reverse=True)
        sel = sel[: src.get("max_items", DEFAULT_MAX_ITEMS) + 6]  # varaa kestosuodatukselle
        for it in sel:
            it["_min"] = src.get("min_minutes")
            it["_max"] = src.get("max_items", DEFAULT_MAX_ITEMS)
        items.extend(sel)
        status.append({"id": src["id"], "ok": ok, "count": len(sel)})
        log(f"{src['id']}: {len(sel)}")

    # YouTube-kestot ja -suodatus API-avaimella
    if key:
        vids = [i["media"] for i in items if i["kind"] == "video" and i.get("duration") is None]
        try:
            det = yt_video_details(vids, key) if vids else {}
            for i in items:
                if i["kind"] == "video" and i["media"] in det:
                    i["duration"] = det[i["media"]]["duration"]
                    if det[i["media"]]["live"]:
                        i["_drop"] = True
        except Exception as ex:  # noqa: BLE001
            log(f"Kestojen haku epäonnistui: {ex}")
    final, per_src = [], {}
    for i in items:
        if i.pop("_drop", False):
            continue
        mn, mx = i.pop("_min", None), i.pop("_max", DEFAULT_MAX_ITEMS)
        if mn and i.get("duration") is not None and i["duration"] < mn * 60:
            continue
        if i.get("duration") is not None and i["kind"] == "video" and i["duration"] < 70:
            continue  # Shorts
        n = per_src.get(i["source_id"], 0)
        if n >= mx:
            continue
        per_src[i["source_id"]] = n + 1
        final.append(i)

    # Löydöt joka N tunti, muuten pidetään edelliset
    dcfg = cfg.get("discover", {})
    if dcfg.get("queries") and dcfg.get("enabled", True):
        disc, cut = prev.get("discover", []), prev.get("discover_cut", [])
        disc_at = prev.get("discover_at")
    else:  # Löydöt pois käytöstä
        disc, cut, disc_at = [], [], None
    due = not disc_at or (now_utc() - parse_date(disc_at)) >= timedelta(hours=dcfg.get("every_hours", 4) - 0.2)
    if key and dcfg.get("queries") and dcfg.get("enabled", True) and due:
        followed = {s.get("channel_id") for s in cfg["sources"] if s.get("type") == "youtube"}
        try:
            d_items, cut = discover(dcfg, followed, key, log)
            disc = [{**x, "published": iso(x["published"])} for x in d_items]
            disc_at = iso(now_utc())
            log(f"Löydöt: {len(disc)} ehdotusta, {len(cut)} karsittu")
        except Exception as ex:  # noqa: BLE001
            log(f"Löydöt epäonnistui: {ex}")

    for i in final:
        if isinstance(i.get("published"), datetime):
            i["published"] = iso(i["published"])
    final = dedupe(final)
    final.sort(key=lambda x: x.get("published") or "", reverse=True)

    news, news_status = prev.get("news", []), []
    if cfg.get("news"):
        try:
            got, news_status = fetch_news(cfg["news"], log, sets)
            failed_src = {f["name"] for f in cfg["news"].get("feeds", [])
                          for st in news_status if st["id"] == f["id"] and not st["ok"]}
            keep = [n for n in news if n.get("source") in failed_src]  # vanhat jutut epäonnistuneista lähteistä
            if got or keep:
                news = sorted(got + keep, key=lambda x: x.get("published") or "", reverse=True)[: cfg["news"].get("max_items", 60)]
        except Exception as ex:  # noqa: BLE001
            log(f"Uutiset epäonnistui: {ex}")

    # Viranomaistiedotteet (Puolustusvoimat, Rajavartiolaitos): näytetään sellaisenaan
    official, official_status = prev.get("official", []), []
    if cfg.get("official"):
        try:
            got, official_status = fetch_news(cfg["official"], log, sets)
            if got:
                official = translate_official(got, prev.get("official", []), cfg, log)
        except Exception as ex:  # noqa: BLE001
            log(f"Tiedotteet epäonnistui: {ex}")

    out = {
        "generated_at": iso(now_utc()),
        "official": official,
        "official_status": official_status,
        "news": news,
        "news_status": news_status,
        "items": final,
        "discover": disc,
        "discover_cut": cut[:30],
        "discover_cut_count": len(cut),
        "discover_at": disc_at,
        "status": status,
    }
    # Maailma viikolla: kansainvälisten lähteiden viikkokooste, oma tiedosto data/world.json
    if cfg.get("world"):
        try:
            import world
            world.run(cfg["world"], {"get": get, "get_json": get_json, "post_json": post_json,
                                     "now_utc": now_utc, "iso": iso, "parse_date": parse_date}, ROOT, log)
        except Exception as ex:  # noqa: BLE001
            log(f"Maailma viikolla epäonnistui: {ex}")
    # Sähkeet (pitkien videoiden tiivistelmät), oma tiedosto data/briefs.json
    if cfg.get("briefs"):
        try:
            import briefs
            store, bpath, changed = briefs.run(cfg["briefs"], ROOT, {
                "get": get, "get_json": get_json, "post_json": post_json, "fetch_youtube_api": fetch_youtube_api,
                "yt_video_details": yt_video_details, "now_utc": now_utc, "iso": iso, "parse_date": parse_date,
            }, log)
            if changed or not os.path.exists(bpath):
                os.makedirs(os.path.dirname(bpath), exist_ok=True)
                with open(bpath + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(store, f, ensure_ascii=False, separators=(",", ":"))
                os.replace(bpath + ".tmp", bpath)
            out["briefs_count"] = len(store.get("items", []))
            out["brief_topics"] = list(dict.fromkeys(c.get("topic", "") for c in cfg["briefs"].get("channels", []) if c.get("topic")))
        except Exception as ex:  # noqa: BLE001
            log(f"Sähkeet epäonnistui: {ex}")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT)
    log(f"Valmis: {len(final)} jaksoa, {len(disc)} löytöä")


if __name__ == "__main__":
    main()
