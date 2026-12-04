#!/usr/bin/env python3
"""Alertes baisses de prix par e-mail (Brevo). Lancé après scrape.py par GitHub Actions.

Pour chaque pays, lit la liste Brevo des abonnés, repère les baisses de prix du jour
(prix-history.json : prix actuel plus bas que le précédent, ou promo « was » dans prix-data.json)
et envoie UN e-mail récapitulatif par abonné, au plus une fois par 24 h et par pays.
Ne plante jamais : si Brevo refuse (compte en révision, expéditeur non vérifié), il écrit l'erreur et continue.
Secrets : BREVO_API_KEY (obligatoire), BREVO_SENDER (adresse expéditeur vérifiée dans Brevo), SITE_URL (facultatif).
"""
import json, os, sys, time, pathlib, datetime, urllib.request, urllib.error

HERE = pathlib.Path(__file__).parent
KEY = os.environ.get("BREVO_API_KEY", "")
SENDER = os.environ.get("BREVO_SENDER") or "bot@vitriniaksa.com"
SITE = os.environ.get("SITE_URL") or "https://vitriniaksa.com/prix.html"
LISTS = {"TN": "Alertes TN", "SA": "Alertes SA", "CA": "Alertes CA", "FR": "Alertes prix"}
COUNTRY = {"TN": "Tunisie", "SA": "Arabie Saoudite", "CA": "Canada", "FR": "France"}
SYM = {"TND": "DT", "SAR": "SAR", "CAD": "CAD $", "EUR": "€"}
CUR = {"TN": "TND", "SA": "SAR", "CA": "CAD", "FR": "EUR"}
STATE = HERE / "alerts-state.json"

def api(method, path, body=None):
    req = urllib.request.Request("https://api.brevo.com/v3" + path, method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={"api-key": KEY, "accept": "application/json", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            t = r.read().decode()
            return json.loads(t) if t else {}
    except urllib.error.HTTPError as e:
        print("Brevo", e.code, path, e.read().decode()[:200]); return None
    except Exception as e:
        print("Brevo erreur", path, e); return None

def drops():
    out = {k: [] for k in LISTS}
    try:
        data = json.load(open(HERE / "prix-data.json")); hist = json.load(open(HERE / "prix-history.json")).get("h", {})
    except Exception as e:
        print("pas de données", e); return out
    for P in data.get("products", []):
        for k in LISTS:
            offs = [o for o in (P.get("offers", {}).get(k) or []) if not o.get("oos")]
            if not offs: continue
            best = min(offs, key=lambda o: o["p"])
            series = (hist.get(P["id"], {}) or {}).get(k) or []
            pct = 0
            if len(series) >= 2 and series[-2][1] > series[-1][1]:
                pct = round((1 - series[-1][1] / series[-2][1]) * 100)
            elif best.get("was") and best["was"] > best["p"]:
                pct = round((1 - best["p"] / best["was"]) * 100)
            if pct >= 5:
                out[k].append({"n": P["name"]["fr"], "s": best["s"], "p": best["p"], "c": best.get("c") or CUR[k], "u": best["u"], "pct": pct})
    try:    # baisses repérées par scrape_all.py (tout le catalogue)
        for k, rows in json.load(open(HERE / "drops-today.json")).get("d", {}).items():
            if k in out: out[k] += [r for r in rows if r.get("pct", 0) >= 5]
    except Exception:
        pass
    for k in out:
        seen, uniq = set(), []
        for x in sorted(out[k], key=lambda x: -x["pct"]):
            if x["u"] not in seen:
                seen.add(x["u"]); uniq.append(x)
        out[k] = uniq
    return out

def html(k, items):
    rows = "".join('<tr><td style="padding:8px 0"><a href="%s" style="color:#5b21b6;font-weight:700;text-decoration:none">%s</a><br><span style="color:#6b6880;font-size:13px">%s</span></td><td style="padding:8px 0;text-align:right;white-space:nowrap"><b>%s %s</b><br><span style="color:#be123c;font-weight:700">-%d %%</span></td></tr>'
        % (i["u"], i["n"], i["s"], ("%g" % i["p"]), SYM.get(i["c"], i["c"]), i["pct"]) for i in items[:8])
    return ('<div style="font-family:Arial,sans-serif;max-width:520px;margin:auto"><h2>🔔 Baisses de prix – %s</h2><table width="100%%">%s</table>'
        '<p><a href="%s" style="background:#7c3aed;color:#fff;padding:10px 18px;border-radius:999px;text-decoration:none">Voir tous les prix</a></p>'
        '<p style="color:#6b6880;font-size:12px">Price drops – %s. Prix tels qu’affichés par les boutiques. Pour te désinscrire, réponds « STOP » à cet e-mail.</p></div>') % (COUNTRY[k], rows, SITE, COUNTRY[k])

def main():
    if not KEY: print("BREVO_API_KEY absent : alertes ignorées"); return
    state = json.load(open(STATE)) if STATE.exists() else {"sent": {}, "seen": []}
    lists = api("GET", "/contacts/lists?limit=50")
    if not lists: return
    ids = {l["name"]: l["id"] for l in lists.get("lists", [])}
    D = drops(); now = time.time(); changed = False
    for k, name in LISTS.items():
        if now - state["sent"].get(k, 0) < 23 * 3600: continue
        items = [i for i in D[k] if (i["u"] + "|" + str(i["p"])) not in state["seen"]]
        if not items or name not in ids: continue
        contacts, off = [], 0
        while True:
            r = api("GET", "/contacts/lists/%d/contacts?limit=500&offset=%d" % (ids[name], off))
            if not r: break
            c = r.get("contacts", []); contacts += [x["email"] for x in c if not x.get("emailBlacklisted")]
            if len(c) < 500: break
            off += 500
        ok = 0
        for em in contacts:
            r = api("POST", "/smtp/email", {"sender": {"name": "Vitrinia Prix", "email": SENDER}, "to": [{"email": em}],
                "subject": "🔔 Baisses de prix – %s (%d)" % (COUNTRY[k], len(items)), "htmlContent": html(k, items)})
            if r is not None: ok += 1
            time.sleep(0.2)
        print(k, len(items), "baisses,", ok, "/", len(contacts), "e-mails envoyés")
        if ok or not contacts:
            state["sent"][k] = now; state["seen"] = (state["seen"] + [i["u"] + "|" + str(i["p"]) for i in items])[-2000:]; changed = True
    if changed: json.dump(state, open(STATE, "w"), indent=1)

if __name__ == "__main__":
    main()
