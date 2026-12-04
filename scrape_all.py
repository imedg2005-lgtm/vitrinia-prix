#!/usr/bin/env python3
"""Robot « catalogue complet » : relit chaque heure une partie des fiches produits du catalogue (la page prix.html publiée).

- Une file par boutique, 2 secondes minimum entre deux requêtes vers la même boutique,
  robots.txt respecté, arrêt immédiat pour une boutique qui refuse (403/429/captcha) : on ne contourne JAMAIS un blocage.
- Chaque boutique reprend là où elle s'était arrêtée (live-cursor.json) : le catalogue entier est relu en quelques heures.
- Ne publie que les écarts avec le catalogue de départ (prix-live.json) : la page les applique par adresse (URL).
- Garde un historique des prix (prix-history.json, un point quand le meilleur prix change), les baisses du jour
  (drops-today.json, lu par alerts.py) et un rapport (prix-live-report.json).
- Un écart de prix anormal (moins de 40 % ou plus de 160 % de l'ancien prix) est ignoré et signalé.
Usage : python3 scrape_all.py   (variable BUDGET_S = durée maximale en secondes, 1200 par défaut)
"""
import json, os, re, sys, time, pathlib, datetime, threading, collections
import net, scrape

HERE = pathlib.Path(__file__).parent
CAT_URL = os.environ.get("CATALOGUE_URL") or "https://raw.githubusercontent.com/imedg2005-lgtm/vitrinia-prix/main/prix-site.html"   # la page (copie GitHub) = le catalogue
LIVE = HERE / "prix-live.json"
CURSOR = HERE / "live-cursor.json"
HIST = HERE / "prix-history.json"
DROPS = HERE / "drops-today.json"
REPORT = HERE / "prix-live-report.json"
BUDGET = int(os.environ.get("BUDGET_S", "1200"))
NOT_PRODUCT = re.compile(r"/(c|category|categories|collections?|marque|brand|rayon|recherche|search)/", re.I)
OOS = re.compile(r"OutOfStock|SoldOut|Discontinued", re.I)
META_PRICE = [re.compile(p, re.I) for p in (
    r'<meta[^>]+property=["\'](?:product|og):price:amount["\'][^>]+content=["\']([\d.,\s]+)',
    r'<meta[^>]+content=["\']([\d.,\s]+)["\'][^>]+property=["\'](?:product|og):price:amount',
    r'itemprop=["\']price["\'][^>]+content=["\']([\d.,\s]+)')]
lock = threading.Lock()


def load_catalogue():
    """Lit le catalogue directement dans la page publiée (var DATA={...}) : une seule source de vérité."""
    import urllib.request
    try:
        req = urllib.request.Request(CAT_URL, headers={"User-Agent": net.UA})
        txt = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "replace")
        i = txt.index("var DATA=") + len("var DATA=")
        data, _ = json.JSONDecoder().raw_decode(txt[i:])
        try:  # produits France : fichier séparé
            rq = urllib.request.Request(CAT_URL.rsplit("/", 1)[0] + "/prix-fr.json", headers={"User-Agent": net.UA})
            data["products"] = data.get("products", []) + json.loads(urllib.request.urlopen(rq, timeout=60).read().decode("utf-8")).get("products", [])
        except Exception as e2:
            print("prix-fr.json illisible :", e2)
    except Exception as e:
        print("catalogue illisible :", e)
        return {"offers": [], "names": {}}
    offers = []
    for P in data.get("products", []):
        for k, lst in (P.get("offers") or {}).items():
            for o in lst:
                if o.get("u") and o.get("p"):
                    offers.append([P["id"], k, o.get("s", ""), o.get("c", ""), o["p"], o["u"], 1 if o.get("oos") else 0])
    return {"offers": offers, "names": {}}


def nice(url, pid):
    """Nom lisible tiré de l'adresse de la fiche (pour les e-mails)."""
    import urllib.parse
    seg = [x for x in urllib.parse.unquote(url.split("?")[0]).rstrip("/").split("/") if x][-1]
    seg = re.sub(r"\.(html?|php)$", "", seg)
    seg = re.sub(r"^\d+-", "", seg)
    return re.sub(r"[-_]+", " ", seg).strip()[:70] or pid


def to_float(x):
    try:
        return float(str(x).replace(" ", "").replace(" ", "").replace(",", "."))
    except Exception:
        return None


def read_page(url, cur):
    """Retourne ('ok', prix) / ('oos', None) / (None, None) si illisible."""
    html = net.get(url)
    if not html:
        return None, None
    for prod in scrape.jsonld_products(html):
        p = scrape.price_of(prod, cur)
        if p:
            return "ok", p
    if "/products/" in url:                       # repli Shopify : prix exact en centimes
        p = scrape.shopify_price(url)
        if p:
            return "ok", p
    for rx in META_PRICE:
        m = rx.search(html)
        if m and to_float(m.group(1)):
            return "ok", to_float(m.group(1))
    if any(OOS.search(str(prod.get("offers", ""))) for prod in scrape.jsonld_products(html)):
        return "oos", None
    return None, None


def worker(host, items, cursor, live, base, deadline, stats, drops, now_s):
    n = len(items)
    i = cursor.get(host, 0) % n if n else 0
    done = 0
    while done < n and time.time() < deadline:
        pid, k, seller, cur, p0, url, oos0 = items[i % n]
        i += 1
        done += 1
        if host in net._blocked:
            stats["blocked_hosts"].add(host)
            break
        status, p = read_page(url, cur)
        with lock:
            if status is None:
                stats["fail"] += 1
                continue
            stats["ok"] += 1
            prev = live.get(url) or [p0, oos0, 0, ""]
            if status == "oos":
                new = [prev[0], 1, prev[2] if len(prev) > 2 else 0, prev[3] if len(prev) > 3 else ""]
            else:
                if prev[0] and not (0.4 <= p / prev[0] <= 1.6):
                    stats["suspect"].append("%s %s: %s -> %s" % (pid, seller, prev[0], p))
                    continue
                was, dts = (prev[2] if len(prev) > 2 else 0), (prev[3] if len(prev) > 3 else "")
                if p < prev[0] * 0.99:
                    was, dts = prev[0], now_s
                    if p <= prev[0] * 0.95:
                        drops[k].append({"n": nice(url, pid), "s": seller, "p": p, "c": cur, "u": url,
                                         "pct": round((1 - p / prev[0]) * 100), "t": now_s})
                elif p == prev[0] and was and dts < (datetime.datetime.utcnow() - datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%MZ"):
                    was, dts = 0, ""
                new = [p, 0, was, dts]
            if new[0] == p0 and not new[1] and not oos0 and not new[2]:
                live.pop(url, None)       # revenu au prix du catalogue : plus d'écart à publier
            elif not (new[0] == p0 and new[1] == oos0 and not new[2]):
                live[url] = new
    cursor[host] = i % n if n else 0


def update_history(base, live):
    h = {}
    if HIST.exists():
        try:
            h = json.loads(HIST.read_text(encoding="utf-8")).get("h", {})
        except Exception:
            h = {}
    today = datetime.date.today().isoformat()
    try:
        tracked = {p["id"] for p in json.loads((HERE / "products.json").read_text(encoding="utf-8"))}
    except Exception:
        tracked = set()          # les produits suivis de près par scrape.py gardent leur propre historique
    best = {}
    for pid, k, seller, cur, p0, url, oos0 in base["offers"]:
        v = live.get(url) or [p0, oos0]
        if pid in tracked or v[1]:
            continue
        key = (pid, k)
        if key not in best or v[0] < best[key][0]:
            best[key] = (v[0], cur)
    added = 0
    for (pid, k), (p, cur) in best.items():
        series = h.setdefault(pid, {}).setdefault(k, [])
        if series and series[-1][1] == p and series[-1][2] == cur:
            continue
        if series and series[-1][0] == today:
            series[-1] = [today, p, cur]
        else:
            series.append([today, p, cur])
        del series[:-120]
        added += 1
    HIST.write_text(json.dumps({"h": h}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return added


def main():
    base = load_catalogue()
    if not base["offers"]:
        print("catalogue indisponible (%s) : rien à faire" % CAT_URL)
        REPORT.write_text(json.dumps({"ts": datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%MZ"), "erreur": "catalogue indisponible", "url": CAT_URL}, ensure_ascii=False), encoding="utf-8")
        return
    live = json.loads(LIVE.read_text(encoding="utf-8")).get("o", {}) if LIVE.exists() else {}
    cursor = json.loads(CURSOR.read_text(encoding="utf-8")) if CURSOR.exists() else {}
    byhost = collections.defaultdict(list)
    for o in base["offers"]:
        if NOT_PRODUCT.search(o[5]) or not o[5].startswith("http"):
            continue
        byhost[net.host(o[5])].append(o)
    for h in byhost:
        byhost[h].sort(key=lambda o: o[5])
    now_s = datetime.datetime.utcnow().strftime("%Y-%m-%dT%H:%MZ")
    stats = {"ok": 0, "fail": 0, "suspect": [], "blocked_hosts": set()}
    drops = {k: [] for k in ("TN", "SA", "CA", "FR")}
    deadline = time.time() + BUDGET
    threads = [threading.Thread(target=worker, args=(h, its, cursor, live, base, deadline, stats, drops, now_s), daemon=True)
               for h, its in byhost.items()]
    for t in threads:
        t.start()
    for t in threads:
        t.join(max(1, deadline - time.time() + 60))
    # baisses des dernières 24 h (lues par alerts.py)
    cut = (datetime.datetime.utcnow() - datetime.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%MZ")
    old = {}
    if DROPS.exists():
        try:
            old = json.loads(DROPS.read_text(encoding="utf-8")).get("d", {})
        except Exception:
            old = {}
    outd = {}
    for k in drops:
        seen, rows = set(), []
        for r in drops[k] + [x for x in old.get(k, []) if x.get("t", "") >= cut]:
            key = r["u"] + "|" + str(r["p"])
            if key not in seen:
                seen.add(key)
                rows.append(r)
        outd[k] = sorted(rows, key=lambda r: -r["pct"])[:200]
    DROPS.write_text(json.dumps({"ts": now_s, "d": outd}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    LIVE.write_text(json.dumps({"date": datetime.date.today().isoformat(), "ts": now_s, "o": live}, ensure_ascii=False, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    CURSOR.write_text(json.dumps(cursor, sort_keys=True), encoding="utf-8")
    added = update_history(base, live)
    rep = {"ts": now_s, "offres_lues": stats["ok"], "illisibles": stats["fail"], "ecarts_publies": len(live),
           "boutiques": len(byhost), "boutiques_bloquees": sorted(stats["blocked_hosts"]),
           "reseau": net.STATS, "suspects": stats["suspect"][:50], "points_historique": added,
           "baisses_24h": {k: len(v) for k, v in outd.items()}}
    REPORT.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: rep[k] for k in ("offres_lues", "illisibles", "ecarts_publies", "boutiques_bloquees", "baisses_24h")}, ensure_ascii=False))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a").write("### Catalogue complet %s\n- offres lues : %d · illisibles : %d · écarts publiés : %d\n- boutiques bloquées : %s\n" % (now_s, stats["ok"], stats["fail"], len(live), ", ".join(sorted(stats["blocked_hosts"])) or "aucune"))


if __name__ == "__main__":
    main()
