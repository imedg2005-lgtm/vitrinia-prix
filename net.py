"""Réseau poli et prudent : robots.txt respecté, délai par site, pause si un site refuse, nouvelles tentatives."""
import time, urllib.request, urllib.error, urllib.robotparser, urllib.parse, sys
UA = "Mozilla/5.0 (compatible; VitriniaPrixBot/2.0; +https://vitriniaksa.com)"
MIN_GAP = 2.0          # secondes minimum entre deux requêtes vers le même site
_last, _blocked, _robots = {}, {}, {}
STATS = {"ok": 0, "fail": 0, "blocked": 0, "robots": 0}

def host(u): return urllib.parse.urlparse(u).netloc

def allowed(url):
    h = host(url)
    if h not in _robots:
        rp = urllib.robotparser.RobotFileParser()
        try:
            req = urllib.request.Request(f"https://{h}/robots.txt", headers={"User-Agent": UA})
            rp.parse(urllib.request.urlopen(req, timeout=15).read().decode("utf-8", "replace").splitlines())
            _robots[h] = rp
        except Exception:
            _robots[h] = None   # robots.txt illisible : on continue avec prudence
    rp = _robots[h]
    return True if rp is None else rp.can_fetch(UA, url)

def get(url, tries=3, accept="text/html,application/json;q=0.9,*/*;q=0.5"):
    """Retourne le texte, ou None. Ne contourne jamais un blocage : si le site refuse, on s'arrête pour ce site."""
    h = host(url)
    if h in _blocked: return None
    if not allowed(url):
        STATS["robots"] += 1; print(f"[robots] interdit: {url}", file=sys.stderr); return None
    for i in range(tries):
        wait = MIN_GAP - (time.time() - _last.get(h, 0))
        if wait > 0: time.sleep(wait)
        _last[h] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept, "Accept-Language": "fr,en;q=0.8,ar;q=0.6"})
            with urllib.request.urlopen(req, timeout=25) as r:
                body = r.read().decode("utf-8", "replace")
            if "captcha" in body[:4000].lower() and len(body) < 20000:
                _blocked[h] = 1; STATS["blocked"] += 1; print(f"[bloqué] captcha: {h}", file=sys.stderr); return None
            STATS["ok"] += 1; return body
        except urllib.error.HTTPError as e:
            if e.code in (401, 403, 429):
                _blocked[h] = 1; STATS["blocked"] += 1; print(f"[bloqué] {e.code}: {h} (on laisse ce site tranquille)", file=sys.stderr); return None
            if e.code == 404: STATS["fail"] += 1; return None
        except Exception as e:
            print(f"[!] {url}: {e}", file=sys.stderr)
        time.sleep(3 * (i + 1))
    STATS["fail"] += 1
    return None
