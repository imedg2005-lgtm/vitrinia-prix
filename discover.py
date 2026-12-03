"""Découverte automatique : lit les flux produits publics (Shopify /products.json, WooCommerce Store API)
et ne crée un produit comparable QUE si le même code-barres (GTIN/EAN) existe dans au moins 2 pays.
Tout le reste est rangé dans candidates.json pour contrôle : on préfère rater un produit que comparer deux produits différents."""
import json, re, pathlib, urllib.parse
import net
HERE = pathlib.Path(__file__).parent
CUR = {"TN": "TND", "SA": "SAR", "CA": "CAD"}
MAX_PAGES = 4

def digits(s):
    d = re.sub(r"\D", "", str(s or ""))
    return d if len(d) in (8, 12, 13, 14) and not set(d) <= {"0"} else None

def shopify(src, country):
    out = []
    for feed in src["feeds"]:
        for page in range(1, MAX_PAGES + 1):
            txt = net.get(f"{src['site']}{feed.rstrip('/')}/products.json?limit=250&page={page}", accept="application/json")
            if not txt: break
            try: items = json.loads(txt).get("products", [])
            except Exception: break
            if not items: break
            for p in items:
                for v in p.get("variants", []):
                    try: price = float(v.get("price"))
                    except Exception: continue
                    if not v.get("available", True) or price <= 0: continue
                    title = p["title"] + ("" if v.get("title") in (None, "Default Title") else " – " + v["title"])
                    img = (p.get("images") or [{}])[0].get("src")
                    out.append({"vendor": src["vendor"], "country": country, "title": title, "brand": p.get("vendor"), "price": price,
                                "cur": CUR[country], "url": f"{src['site']}/products/{p['handle']}", "img": img, "gtin": digits(v.get("barcode"))})
            if len(items) < 250: break
    return out

def woo(src, country):
    out = []
    for page in range(1, MAX_PAGES + 1):
        txt = net.get(f"{src['site']}/wp-json/wc/store/v1/products?per_page=100&page={page}", accept="application/json")
        if not txt: break
        try: items = json.loads(txt)
        except Exception: break
        if not isinstance(items, list) or not items: break
        for p in items:
"""Découverte automatique : lit les flux produits publics (Shopify /products.json, WooCommerce Store API)
et ne crée un produit comparable QUE si le même code-barres (GTIN/EAN) existe chez au moins 2 vendeurs d'un même pays.
Tout le reste est rangé dans candidates.json pour contrôle : on préfère rater un produit que comparer deux produits différents."""
import json, re, pathlib, urllib.parse
import net
HERE = pathlib.Path(__file__).parent
CUR = {"TN": "TND", "SA": "SAR", "CA": "CAD"}
MAX_PAGES = 4

def digits(s):
    d = re.sub(r"\D", "", str(s or ""))
    return d if len(d) in (8, 12, 13, 14) and not set(d) <= {"0"} else None

def shopify(src, country):
    out = []
    for feed in src["feeds"]:
        for page in range(1, MAX_PAGES + 1):
            txt = net.get(f"{src['site']}{feed.rstrip('/')}/products.json?limit=250&page={page}", accept="application/json")
            if not txt: break
            try: items = json.loads(txt).get("products", [])
            except Exception: break
            if not items: break
            for p in items:
                for v in p.get("variants", []):
                    try: price = float(v.get("price"))
                    except Exception: continue
                    if not v.get("available", True) or price <= 0: continue
                    title = p["title"] + ("" if v.get("title") in (None, "Default Title") else " – " + v["title"])
                    img = (p.get("images") or [{}])[0].get("src")
                    out.append({"vendor": src["vendor"], "country": country, "title": title, "brand": p.get("vendor"), "price": price,
                                "cur": CUR[country], "url": f"{src['site']}/products/{p['handle']}", "img": img, "gtin": digits(v.get("barcode") or v.get("sku"))})
            if len(items) < 250: break
    return out

def woo(src, country):
    out = []
    for page in range(1, MAX_PAGES + 1):
        txt = net.get(f"{src['site']}/wp-json/wc/store/v1/products?per_page=100&page={page}", accept="application/json")
        if not txt: break
        try: items = json.loads(txt)
        except Exception: break
        if not isinstance(items, list) or not items: break
        for p in items:
            pr = p.get("prices", {})
            try: price = int(pr.get("price")) / (10 ** int(pr.get("currency_minor_unit", 2)))
            except Exception: continue
            if not p.get("is_in_stock", True) or price <= 0: continue
            img = (p.get("images") or [{}])[0].get("src")
            out.append({"vendor": src["vendor"], "country": country, "title": re.sub("<[^>]+>", "", p.get("name", "")), "brand": None, "price": price,
                        "cur": CUR[country], "url": p.get("permalink"), "img": img, "gtin": digits(p.get("sku"))})
        if len(items) < 100: break
    return out

def guess_cat(title, default):
    t = title.lower()
    if re.search(r"eau de|parfum|edp|edt|cologne|musk|oud", t): return "parfums"
    if re.search(r"sneaker|shoe|chaussure|basket|samba|air force|jordan|running|football|ballon", t): return "sport"
    return default

def run():
    src = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
    cands = []
    for country, lst in src.items():
        for s in lst:
            try: cands += (shopify if s["kind"] == "shopify" else woo)(s, country)
            except Exception as e: print(f"[!] découverte {s['vendor']}: {e}")
            s_cat = s.get("cat")
            for c in cands:
                if c["vendor"] == s["vendor"]: c.setdefault("cat", guess_cat(c["title"], s_cat))
    by = {}
    for c in cands:
        if c["gtin"]: by.setdefault(c["gtin"], []).append(c)
    def comparable(lst):  # la comparaison se fait DANS un pays : au moins 2 vendeurs différents dans le même pays
        return any(len({c["vendor"] for c in lst if c["country"] == k}) >= 2 for k in CUR)
    auto, leftovers = [], [c for c in cands if not c["gtin"] or not comparable(by[c["gtin"]])]
    for g, lst in by.items():
        if not comparable(lst): continue
        first = lst[0]; offers = {"TN": [], "SA": [], "CA": []}
        for c in sorted(lst, key=lambda c: c["price"]):
            offers[c["country"]].append({"s": c["vendor"], "p": c["price"], "c": c["cur"], "u": c["url"]})
        t = first["title"]
        auto.append({"id": f"gtin-{g}", "cat": first.get("cat"), "emoji": {"parfums": "🌸", "sport": "👟"}.get(first.get("cat"), "🛍️"),
                     "name": {"fr": t, "ar": t, "en": t}, "maker": first.get("brand"), "img": first.get("img"), "specs": [{"k": {"fr": "Code-barres", "ar": "الباركود", "en": "Barcode"}, "v": {"fr": g, "ar": g, "en": g}}], "offers": offers})
    (HERE / "auto-products.json").write_text(json.dumps(auto, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "candidates.json").write_text(json.dumps(leftovers[:3000], ensure_ascii=False), encoding="utf-8")
    print(f"découverte: {len(cands)} fiches lues, {len(auto)} produits comparables (même code-barres chez 2 vendeurs d'un même pays), {len(leftovers)} candidats à contrôler")
    return auto

if __name__ == "__main__": run()
            pr = p.get("prices", {})
            try: price = int(pr.get("price")) / (10 ** int(pr.get("currency_minor_unit", 2)))
            except Exception: continue
            if not p.get("is_in_stock", True) or price <= 0: continue
            img = (p.get("images") or [{}])[0].get("src")
            out.append({"vendor": src["vendor"], "country": country, "title": re.sub("<[^>]+>", "", p.get("name", "")), "brand": None, "price": price,
                        "cur": CUR[country], "url": p.get("permalink"), "img": img, "gtin": digits(p.get("sku"))})
        if len(items) < 100: break
    return out

def guess_cat(title, default):
    t = title.lower()
    if re.search(r"eau de|parfum|edp|edt|cologne|musk|oud", t): return "parfums"
    if re.search(r"sneaker|shoe|chaussure|basket|samba|air force|jordan|running|football|ballon", t): return "sport"
    return default

def run():
    src = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))
    cands = []
    for country, lst in src.items():
        for s in lst:
            try: cands += (shopify if s["kind"] == "shopify" else woo)(s, country)
            except Exception as e: print(f"[!] découverte {s['vendor']}: {e}")
            s_cat = s.get("cat")
            for c in cands:
                if c["vendor"] == s["vendor"]: c.setdefault("cat", guess_cat(c["title"], s_cat))
    by = {}
    for c in cands:
        if c["gtin"]: by.setdefault(c["gtin"], []).append(c)
    auto, leftovers = [], [c for c in cands if not c["gtin"] or len({x["country"] for x in by[c["gtin"]]}) < 2]
    for g, lst in by.items():
        if len({c["country"] for c in lst}) < 2: continue
        first = lst[0]; offers = {"TN": [], "SA": [], "CA": []}
        for c in sorted(lst, key=lambda c: c["price"]):
            offers[c["country"]].append({"s": c["vendor"], "p": c["price"], "c": c["cur"], "u": c["url"]})
        t = first["title"]
        auto.append({"id": f"gtin-{g}", "cat": first.get("cat"), "emoji": {"parfums": "🌸", "sport": "👟"}.get(first.get("cat"), "🛍️"),
                     "name": {"fr": t, "ar": t, "en": t}, "maker": first.get("brand"), "img": first.get("img"), "specs": [{"k": {"fr": "Code-barres", "ar": "الباركود", "en": "Barcode"}, "v": {"fr": g, "ar": g, "en": g}}], "offers": offers})
    (HERE / "auto-products.json").write_text(json.dumps(auto, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "candidates.json").write_text(json.dumps(leftovers[:3000], ensure_ascii=False), encoding="utf-8")
    print(f"découverte: {len(cands)} fiches lues, {len(auto)} produits comparables (code-barres commun), {len(leftovers)} candidats à contrôler")
    return auto

if __name__ == "__main__": run()
