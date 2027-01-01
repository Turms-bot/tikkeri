"""Maailma viikolla: kansainvälisten uutislähteiden viikkokooste.

Joka ajossa kansainvälisten lähteiden otsikot kerätään viikon pooliin (data/world_pool.json).
Kerran viikossa (maanantaina, ensimmäisellä ajolla) Gemini kokoaa poolista 6–8 globaalisti
merkittävää aihetta, jotka jäävät pohjoismaisessa mediassa helposti vähälle huomiolle.
Kooste tallennetaan data/world.json-tiedostoon (viimeiset 8 viikkoa).
"""
import html
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    HEL = ZoneInfo("Europe/Helsinki")
except Exception:  # noqa: BLE001
    HEL = timezone(timedelta(hours=2))

GEMINI = "https://generativelanguage.googleapis.com/v1beta/"

PROMPT = """Olet kokenut ulkomaantoimittaja, joka laatii suomalaiselle lukijalle viikoittaisen katsauksen
"Maailma viikolla". Alla on kansainvälisten uutislähteiden otsikoita ja ingressejä viimeisen viikon ajalta.

TEHTÄVÄ
Valitse materiaalista {n_min}–{n_max} globaalisti merkittävää aihetta, jotka jäävät pohjoismaisessa
mediassa helposti vähälle huomiolle. Merkittävyyttä lisäävät: suuri määrä ihmisiä vaikutuspiirissä,
vaikutus alueelliseen vakauteen, humanitaarinen hätä, sekä vaikutukset Eurooppaan tai Suomeen
(esim. kauppareitit, raaka-aineet, muuttoliike, energia, turvallisuus).

JÄTÄ POIS aiheet, joita suomalainen media seuraa jo tiiviisti: Venäjän hyökkäyssota Ukrainassa,
Yhdysvaltain sisäpolitiikka sekä Pohjoismaiden ja EU:n sisäiset asiat. Jätä pois myös urheilu,
viihde, julkkisuutiset ja yksittäiset onnettomuudet, ellei niillä ole laajempaa merkitystä.
Valitse mukaan ainakin yksi aihe, joka ei ole sota tai katastrofi (esim. talous, teknologia,
ilmasto, yhteiskunnallinen kehitys), jos materiaalissa on sellainen.

SÄÄNNÖT
- Käytä VAIN alla olevaa materiaalia. Älä lisää omaa taustatietoa, lukuja tai arvioita.
- Luvut (uhrit, pakolaiset, summat) vain, jos ne löytyvät materiaalista. Kerro luvun lähde.
- Erottele tapahtuneet asiat osapuolten väitteistä ja arvioista ("X:n mukaan…").
- Jos lähteet kertovat asiasta eri tavoin, mainitse se.
- Kirjoita selkeää, asiallista suomea. Maiden ja henkilöiden nimet suomalaisessa asussa.
- Merkitse jokaiseen aiheeseen materiaalin tunnisteet (id), joihin teksti perustuu.

PALAUTA JSON:
{{
  "intro": "2–3 virkkeen yleiskuva viikosta",
  "topics": [
    {{
      "title": "lyhyt otsikko suomeksi",
      "region": "maa tai alue",
      "kind": "konflikti | humanitaarinen | politiikka | talous | ilmasto | teknologia | muu",
      "summary": "3–5 virkettä: mitä on tapahtunut",
      "why": "1–2 virkettä: miksi tämä on merkittävää, myös Euroopan tai Suomen kannalta jos materiaali antaa siihen perusteen",
      "facts": ["keskeinen luku tai fakta (lähde)", "..."],
      "ids": [1, 2, 3]
    }}
  ]
}}

MATERIAALI ({n_items} juttua, {n_sources} lähdettä, {period}):
"""


def _clean(s, limit=400):
    s = html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(s or "")))
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def _week(dt):
    y, w, _ = dt.astimezone(HEL).isocalendar()
    return f"{y}-W{w:02d}"


def collect(cfg, h, pool, log):
    """Lisää syötteiden uudet jutut pooliin. Palauttaa lähdekohtaisen tilan."""
    status = {}
    now = h["now_utc"]()
    keep_from = now - timedelta(days=cfg.get("pool_days", 8))
    seen = {p["url"] for p in pool}
    for f in cfg.get("feeds", []):
        if f.get("enabled") is False:
            continue
        try:
            root = ET.fromstring(h["get"](f["rss"], timeout=30))
            new = 0
            for it in root.iter("item"):
                url = (it.findtext("link") or "").strip()
                title = _clean(it.findtext("title"), 220)
                pub = h["parse_date"](it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date"))
                if not url.startswith("http") or not title or url in seen or (pub and pub < keep_from):
                    continue
                pool.append({"url": url, "title": title, "summary": _clean(it.findtext("description")),
                             "source": f["name"], "published": h["iso"](pub or now)})
                seen.add(url)
                new += 1
            status[f["id"]] = {"ok": True, "new": new}
        except Exception as ex:  # noqa: BLE001
            status[f["id"]] = {"ok": False, "error": str(ex)[:200]}
            log(f"Maailma: {f['id']}: {str(ex)[:150]}")
    pool[:] = [p for p in pool if (h["parse_date"](p["published"]) or now) >= keep_from]
    return status


def _ask(h, key, models, prompt, log):
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.3, "responseMimeType": "application/json"}}
    last = None
    for m in models[:3]:
        try:
            res = h["post_json"](GEMINI + f"models/{m}:generateContent", body, {"x-goog-api-key": key}, timeout=180)
            text = "".join(p.get("text", "") for p in res["candidates"][0]["content"]["parts"])
            data = json.loads(re.sub(r"^```(?:json)?|```$", "", text.strip()).strip())
            if not data.get("topics"):
                raise ValueError("tyhjä kooste")
            return data, m
        except Exception as ex:  # noqa: BLE001
            last = ex
            log(f"  Maailma-kooste {m}: {str(ex)[:150]}")
    raise last


def make_digest(cfg, h, pool, key, models, log):
    items = sorted(pool, key=lambda p: p["published"], reverse=True)[: cfg.get("max_items", 900)]
    if len(items) < cfg.get("min_items", 30):
        raise ValueError(f"liian vähän materiaalia ({len(items)})")
    lines = [f"[{i}] {p['published'][:10]} | {p['source']} | {p['title']} — {p['summary']}" for i, p in enumerate(items, 1)]
    dates = [p["published"][:10] for p in items]
    period = f"{min(dates)}–{max(dates)}"
    sources = sorted({p["source"] for p in items})
    prompt = PROMPT.format(n_min=cfg.get("topics_min", 6), n_max=cfg.get("topics_max", 8), n_items=len(items),
                           n_sources=len(sources), period=period) + "\n".join(lines)
    data, model = _ask(h, key, models, prompt, log)
    topics = []
    for t in data.get("topics", []):
        refs = [items[i - 1] for i in t.get("ids", []) if isinstance(i, int) and 1 <= i <= len(items)]
        if not refs:
            continue  # aihe ilman lähdettä materiaalissa: ei julkaista
        topics.append({
            "title": str(t.get("title", "")).strip(), "region": str(t.get("region", "")).strip(),
            "kind": str(t.get("kind", "")).strip(), "summary": str(t.get("summary", "")).strip(),
            "why": str(t.get("why", "")).strip(), "facts": [str(x) for x in t.get("facts", []) if str(x).strip()][:6],
            "n_items": len(refs), "n_sources": len({r["source"] for r in refs}),
            "sources": [{"source": r["source"], "title": r["title"], "url": r["url"], "published": r["published"]}
                        for r in sorted(refs, key=lambda r: r["published"], reverse=True)[:6]],
        })
    if not topics:
        raise ValueError("koosteessa ei aiheita, joilla olisi lähde")
    now = h["now_utc"]()
    return {"week": _week(now), "generated_at": h["iso"](now), "period": period, "model": model,
            "n_items": len(items), "sources": sources, "intro": str(data.get("intro", "")).strip(), "topics": topics}


def run(cfg, h, root, log):
    """Kutsutaan fetch_feeds.py:stä joka ajossa."""
    if not cfg or cfg.get("enabled") is False:
        return
    pool_path = os.path.join(root, "data", "world_pool.json")
    out_path = os.path.join(root, "data", "world.json")
    pool = json.load(open(pool_path, encoding="utf-8")) if os.path.exists(pool_path) else []
    store = json.load(open(out_path, encoding="utf-8")) if os.path.exists(out_path) else {"issues": []}
    store["status"] = collect(cfg, h, pool, log)
    json.dump(pool, open(pool_path, "w", encoding="utf-8"), ensure_ascii=False)

    now = h["now_utc"]()
    latest = store["issues"][0] if store["issues"] else None
    due = latest is None or (latest["week"] != _week(now) and now.astimezone(HEL).weekday() == cfg.get("weekday", 0)) \
        or (latest and h["parse_date"](latest["generated_at"]) < now - timedelta(days=8))
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if due and key:
        try:
            import briefs
            models = briefs.pick_models(h["get_json"], key, cfg.get("model", "auto"))
            issue = make_digest(cfg, h, pool, key, models, log)
            store["issues"] = [issue] + [i for i in store["issues"] if i["week"] != issue["week"]]
            store["issues"] = store["issues"][: cfg.get("keep_issues", 8)]
            store["error"] = None
            log(f"Maailma viikolla: kooste {issue['week']} valmis, {len(issue['topics'])} aihetta {issue['n_items']} jutusta")
        except Exception as ex:  # noqa: BLE001
            store["error"] = {"at": h["iso"](now), "error": str(ex)[:300]}
            log(f"Maailma viikolla epäonnistui (yritetään seuraavassa ajossa): {str(ex)[:200]}")
    store["pool_size"] = len(pool)
    store["updated_at"] = h["iso"](now)
    json.dump(store, open(out_path, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
