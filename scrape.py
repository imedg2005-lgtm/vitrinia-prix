#!/usr/bin/env python3
"""Robot quotidien : lit le prix de chaque produit chez chaque vendeur et écrit prix-data.json.

Méthode : la plupart des boutiques publient leurs prix dans la page (balise JSON-LD
« schema.org/Product »). On lit cette balise, on vérifie que le titre correspond bien au produit
(must_match / must_not_match : évite l'erreur « autre TV à 389 DT »), puis on garde le prix.
Si une page est illisible, on garde l'ancien prix (marqué périmé après 3 jours) au lieu de planter.
Usage : python3 scrape.py [--offline fichier.html]   (--offline = test sans réseau)
"""
import json, re, sys, time, pathlib, datetime, urllib.request, urllib.error

HERE = pathlib.Path(__file__).parent
OUT = HERE / "prix-data.json"
REPORT = {"suspect": [], "stale": [], "no_data": []}
HIST = HERE / "prix-history.json"
UA = "Mozilla/5.0 (compatible; VitriniaPrixBot/1.0; +https://vitriniaksa.com)"
RATES = {"TND": 1, "SAR": 1.2184, "CAD": 0.4625}  # remplacés par le taux du jour si disponible
CUR = {"TN": "TND", "SA": "SAR", "CA": "CAD"}

import net

def fetch(url):
    txt = net.get(url)
    if txt is None: raise RuntimeError("page indisponible (refus, robots.txt ou erreur)")
    return txt

def shopify_price(url):
    """Repli Shopify : /products/<nom>.js donne le prix exact (en centimes) et la disponibilité."""
    if "/products/" not in url: return None
    txt = net.get(url.split("?")[0].rstrip("/") + ".js", accept="application/json")
    try: j = json.loads(txt)
    except Exception: return None
    vs = [v for v in j.get("variants", []) if v.get("available")]
    return (min(v["price"] for v in vs) / 100.0) if vs else None

def jsonld_products(html):
    found = []
    for m in re.finditer(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', html, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except Exception:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list): stack.extend(d); continue
            if not isinstance(d, dict): continue
            if "@graph" in d: stack.extend(d["@graph"])
            t = d.get("@type")
            if t == "Product" or (isinstance(t, list) and "Product" in t):
                found.append(d)
    return found

def price_of(prod, expect=None):
    offers = prod.get("offers")
    offers = offers if isinstance(offers, list) else [offers] if offers else []
    best = None
    for o in offers:
        if not isinstance(o, dict): continue
        p = o.get("price") or o.get("lowPrice")
        try: p = float(str(p).replace(" ", "").replace(",", "."))
        except Exception: continue
        avail = str(o.get("availability", ""))
        if "OutOfStock" in avail: continue
        cur = o.get("priceCurrency")
        if expect and cur and cur != expect: continue   # mauvaise devise : on ne mélange jamais
        best = p if best is None else min(best, p)
    return best

def matches(title, spec):
    t = title.upper()
    return all(k.upper() in t for k in spec.get("must_match", [])) and not any(k.upper() in t for k in spec.get("must_not_match", []))

def read_offer(html, spec, expect=None):
    for prod in jsonld_products(html):
        title = str(prod.get("name", ""))
        if matches(title, spec):
            p = price_of(prod, expect)
            if p: return p, title
    return None, None

def maker_image(spec, pid):
    """Photo officielle depuis le site du fabricant (og:image), copiée en local dans img/."""
    for page in spec.get("maker", {}).get("pages", []):
        try:
            html = fetch(page)
            m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', html) or re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image', html)
            if not m: continue
            u = m.group(1)
            if u.startswith("//"): u = "https:" + u
            if "logo" in u.lower(): continue  # on ignore le simple logo de la marque
            req = urllib.request.Request(u, headers={"User-Agent": UA if "UA" in globals() else "Mozilla/5.0"})
            data = urllib.request.urlopen(req, timeout=25).read()
            d = HERE / "img"; d.mkdir(exist_ok=True)
            f = d / f"{pid}.jpg"; f.write_bytes(data)
            return f"img/{pid}.jpg"
        except Exception as e:
            print(f"[!] fabricant {pid}: {e}", file=sys.stderr)
        time.sleep(1.5)
    return None

def write_history(products):
    """Historique : un point par jour et par pays (le prix le plus bas en stock). Sert à la courbe des prix."""
    h = {}
    if HIST.exists():
        try: h = json.loads(HIST.read_text(encoding="utf-8")).get("h", {})
        except Exception: h = {}
    today = datetime.date.today().isoformat()
    for p in products:
        for k, offers in p["offers"].items():
            ok = [o for o in offers if not o.get("oos") and not o.get("stale")]
            if not ok: continue
            best = min(ok, key=lambda o: o["p"] / RATES[o["c"]])
            series = h.setdefault(p["id"], {}).setdefault(k, [])
            if series and series[-1][0] == today: series[-1] = [today, best["p"], best["c"]]
            else: series.append([today, best["p"], best["c"]])
            del series[:-400]  # on garde environ 13 mois
    HIST.write_text(json.dumps({"h": h}, ensure_ascii=False), encoding="utf-8")
    print("écrit", HIST)

def main():
    vendors = json.loads((HERE / "vendors.json").read_text(encoding="utf-8"))
    products = json.loads((HERE / "products.json").read_text(encoding="utf-8"))
    old = {}
    if OUT.exists():
        try: old = json.loads(OUT.read_text(encoding="utf-8"))
        except Exception: pass
    old_offers = {(p["id"], k, o["s"]): o for p in old.get("products", []) for k, os_ in p["offers"].items() for o in os_}
    out_products, live = [], {k: set() for k in CUR}
    for pid, spec in products.items():
        offers = {k: [] for k in CUR}
        for country, urls in spec["urls"].items():
            for vkey, url in urls.items():
                vname = vendors[country]["vendors"][vkey]["name"]
                try:
                    price, title = read_offer(fetch(url), spec, CUR[country])
                    if not price: price = shopify_price(url)
                except Exception as e:
                    price, title = None, None
                    print(f"[!] {pid}/{country}/{vkey}: {e}", file=sys.stderr)
                prev = old_offers.get((pid, country, vname))
                if price and prev and not prev.get("stale") and not (0.4 <= price / prev["p"] <= 1.6):
                    print(f"[?] {pid}/{vname}: {prev['p']} -> {price} (écart anormal, ancien prix gardé à vérifier)", file=sys.stderr)
                    REPORT["suspect"].append(f"{pid}/{vname}: {prev['p']} -> {price}")
                    price = None
                if price:
                    off = {"s": vname, "p": price, "c": CUR[country], "u": url}
                    _n = datetime.datetime.now(datetime.timezone.utc); _st = _n.strftime("%Y-%m-%dT%H:%MZ"); _cut = (_n - datetime.timedelta(days=7)).strftime("%Y-%m-%dT%H:%MZ")
                    if prev and price < prev["p"] * 0.99: off["was"], off["dts"] = prev["p"], _st   # baisse détectée
                    elif prev and prev.get("was") and price == prev["p"] and prev.get("dts", "") >= _cut: off["was"], off["dts"] = prev["was"], prev["dts"]   # promo encore récente (7 jours)
                    offers[country].append(off); live[country].add(vname)
                elif (pid, country, vname) in old_offers:
                    keep = old_offers[(pid, country, vname)]; keep["stale"] = True; offers[country].append(keep); REPORT["stale"].append(f"{pid}/{vname}")
                else:
                    REPORT["no_data"].append(f"{pid}/{vname}")
                pass  # la politesse (délai par site) est gérée dans net.py
        for c, seed in spec.get("seed", {}).items():
            if not offers[c]:  # relevé initial (agents) tant que le robot n'a pas de lecture directe
                offers[c] = [dict(x) for x in seed]
        img = maker_image(spec, pid) or spec.get("img")
        out_products.append({"id": pid, "name": spec["name"], "emoji": spec.get("emoji"), "cat": spec.get("cat"), "makerUrl": (spec.get("maker", {}).get("pages") or [None])[0], "img": img, "specs": spec.get("specs"), "maker": spec.get("maker", {}).get("name"), "offers": offers})
    try:
        import discover
        known = {p["id"] for p in out_products}
        for a in discover.run():
            if a["id"] not in known: out_products.append(a)
    except Exception as e:
        print(f"[!] découverte ignorée: {e}", file=sys.stderr)
    vend = {c: [[v["name"], 1 if v["name"] in live[c] else 0] for v in vendors[c]["vendors"].values()] for c in CUR}
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    new = {"date": datetime.date.today().isoformat(), "ts": now, "rates": RATES, "vendors": vend, "products": out_products}
    if old and {k: v for k, v in old.items() if k not in ("ts",)} == {k: v for k, v in new.items() if k != "ts"}:
        new["ts"] = old.get("ts", now)   # rien n'a changé : on ne touche pas au fichier (pas de commit inutile)
    OUT.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
    print("écrit", OUT)
    write_history(out_products)
    rep = {"ts": now, "reseau": net.STATS, "produits": len(out_products), "offres": sum(len(o) for p in out_products for o in p["offers"].values()), **REPORT}
    (HERE / "prix-report.json").write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    import os
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a").write(f"### Robot prix {now}\n- produits : {rep['produits']} · offres : {rep['offres']}\n- réseau : {net.STATS}\n- périmés : {len(REPORT['stale'])} · suspects : {len(REPORT['suspect'])} · sans donnée : {len(REPORT['no_data'])}\n")

if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "--offline":
        spec = next(iter(json.loads((HERE / "products.json").read_text(encoding="utf-8")).values()))
        print(read_offer(pathlib.Path(sys.argv[2]).read_text(encoding="utf-8"), spec))
    else:
        main()
