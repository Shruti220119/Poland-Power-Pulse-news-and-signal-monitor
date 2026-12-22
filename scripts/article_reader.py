"""Poland Power Pulse - article_reader.py v1.0 (18 Dec 2026, stdlib only)

Gets the TEXT of the article behind a news item - including paywalled and unreadable ones - so that every item can
get a real summary. Used by enrich_signals.py and ai_rewrite.py.

Why so many items had no summary: (1) Google News links must be decoded first and that step often fails or is
rate-limited; (2) sites block the default reader or hide the text behind JavaScript / a paywall; (3) when that
happened the item was simply given up on. Now every item goes through a ladder and stops at the first rung that
returns usable text (>= 60 words that really are about the headline):

   1. the publisher's article page            (paragraphs, JSON-LD articleBody, og:description)
   2. the publisher's AMP / print version     (often not paywalled)
   3. the Internet Archive snapshot           (paywalled pages are often archived in full)
   4. the SAME STORY AT ANOTHER FREE PUBLISHER - found by searching the headline in Bing News / Google News,
      keeping only results whose headline matches and that are not on the paywalled-source list
   5. the page teaser (og:description + JSON-LD description) - flagged as basis "teaser", shown as such

read(item) returns {"text", "url", "via", "paywalled", "basis"}; "text" is "" when even the teaser is missing.
"""
import base64, html, json, re, time, urllib.request, xml.etree.ElementTree as ET
from urllib.parse import quote, urlsplit, urlencode, parse_qs, unquote

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0 Safari/537.36 PolandPowerPulse/13",
      "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
      "Accept-Language": "pl,en;q=0.8"}
TIMEOUT = 15
MIN_WORDS = 60                                       # usable article text
TEASER_WORDS = 15                                    # minimum for a teaser-only summary

# subscription sources: the page itself will not give the article, so rung 4 (another publisher) is tried early
PAID_HOSTS = re.compile(r"(argusmedia|montelnews|spglobal|platts|parkiet\.com|pb\.pl|energymonitor|intellinews|bne\.eu|"
                        r"reutersconnect|ft\.com|wsj\.com|bloomberg\.com|rp\.pl/.*premium|wysokienapiecie\.pl/ole|"
                        r"rynekenergii|renewablesnow|inspiratia|marketscreener|riviera|nucnet|upstreamonline|"
                        r"businessinsider\.com\.pl/.*premium|forsal\.pl/.*premium|wnp\.pl/.*premium)", re.I)
PAYWALL_TEXT = re.compile(r"treść dostępna (tylko )?dla (prenumerator|subskrybent|abonent|zalogowan)|"
                          r"dostępn\w+ (tylko )?dla (prenumerator|subskrybent|abonent|zalogowan|użytkownik\w+ premium)|"
                          r"wykup (dostęp|prenumeratę)|zostało \d+% (tekstu|artykułu)|aby (przeczytać|czytać) (cały|dalej)|"
                          r"ten (tekst|artykuł) jest (płatny|dostępny tylko)|artykuł (premium|dla subskrybentów)|"
                          r"subscribe to (read|continue)|subscribers only|this article is (for|available to) subscribers|"
                          r"to continue reading|sign in to read|become a (member|subscriber)|already a subscriber|"
                          r"free trial|premium content|paywall", re.I)
NOISE = re.compile(r"cookie|subscribe|newsletter|zaloguj|log in|sign up|all rights reserved|udostępnij|share this|"
                   r"czytaj także|czytaj też|read also|read more|advertis|reklama|prenumerat|polub nas|follow us|"
                   r"zdjęcie:|photo:|fot\.|źródło:|source:|©|javascript|przeglądark|browser|akceptuj|zgod\w+ na|polityk\w+ prywatności|"
                   r"privacy policy|terms of (use|service)|regulamin", re.I)


# ── text helpers ─────────────────────────────────────────────────────────────
def clean(t):
    t = html.unescape(html.unescape(re.sub(r"<[^>]+>", " ", t or "")))
    return re.sub(r"\s+", " ", t).strip()


def words(t):
    return len(str(t or "").split())


def sentences(t):
    t = re.sub(r"\b(ok|np|tzw|ul|mln|mld|tys|r|nr|godz|Inc|Ltd|Co|Corp|No|St|Mr|Dr|approx|vs|wg|ww|m\.in|pl|al)\.(?=\s)", r"\1§", t or "")
    return [s.replace("§", ".").strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ0-9\"„(])", t) if s.strip()]


def stems(t):
    """5-letter stems so that Polish inflected forms still match each other."""
    return {w[:5] for w in re.findall(r"\w{4,}", (t or "").lower())}


def overlap(a, b):
    A, B = stems(a), stems(b)
    return len(A & B) / max(1, len(A | B))


def about(text, title, need=2):
    """True when the text shares at least `need` content stems with the headline (guards against cookie walls /
       unrelated pages / the wrong article)."""
    return len(stems(text[:3000]) & stems(title)) >= min(need, max(1, len(stems(title)) // 2))


def get(url, data=None, headers=None, limit=3_000_000, timeout=TIMEOUT):
    req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read(limit)
        return r.geturl(), raw.decode(r.headers.get_content_charset() or "utf-8", errors="replace")


# ── Google News link -> publisher URL ────────────────────────────────────────
def gn_id(url):
    p = urlsplit(url or "")
    if p.netloc.lower().endswith("news.google.com"):
        parts = [x for x in p.path.split("/") if x]
        if len(parts) >= 2 and parts[-2] in ("articles", "read"):
            return parts[-1]
    return ""


def gn_decode_old(aid):
    try:
        raw = base64.urlsafe_b64decode(aid + "=" * (-len(aid) % 4))
    except Exception:
        return ""
    m = re.search(rb"https?://[\x21-\x7e]+", raw)
    if not m:
        return ""
    u = m.group(0).decode("ascii", "ignore")
    return "" if "AU_yqL" in u else u


def gn_decode_new(aid):
    _, page = get(f"https://news.google.com/rss/articles/{aid}")
    sg = re.search(r'data-n-a-sg="([^"]+)"', page)
    ts = re.search(r'data-n-a-ts="([^"]+)"', page)
    if not (sg and ts):
        return ""
    inner = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
             '"X","X",1,[1,1,1],1,1,null,0,0,null,0],"%s",%s,"%s"]' % (aid, ts.group(1), sg.group(1)))
    body = "f.req=" + quote(json.dumps([[["Fbv4je", inner]]]))
    _, txt = get("https://news.google.com/_/DotsSplashUi/data/batchexecute", data=body.encode(),
                 headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    parsed = json.loads(txt.split("\n\n")[1])[:-2]
    return json.loads(parsed[0][2])[1]


def resolve(url):
    """Publisher URL for a Google News link ('' when it cannot be decoded). Other URLs are returned unchanged."""
    aid = gn_id(url)
    if not aid:
        return url
    u = gn_decode_old(aid)
    if u:
        return u
    try:
        return gn_decode_new(aid) or ""
    except Exception:
        return ""


# ── article page -> text ─────────────────────────────────────────────────────
P_TAG = re.compile(r"<p\b[^>]*>(.*?)</p>", re.I | re.S)
DROP = re.compile(r"<(script|style|nav|header|footer|aside|form|noscript|figure|figcaption|svg|iframe)\b.*?</\1>", re.I | re.S)
META = re.compile(r'<meta\b[^>]*(?:property|name)\s*=\s*["\'](?:og:description|description|twitter:description)["\'][^>]*>', re.I)
CONTENT = re.compile(r'content\s*=\s*["\']([^"\']{40,})["\']', re.I)
LDJSON = re.compile(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', re.I | re.S)
DIVTXT = re.compile(r"<(?:div|section|article)\b[^>]*>([^<]{120,})", re.I)
ART_BLOCK = re.compile(r"<(article|main)\b[^>]*>(.*?)</\1>", re.I | re.S)


def _walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from _walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from _walk(v)


def _ld(page):
    """JSON-LD NewsArticle: (articleBody, description, free?)  - parsed as JSON, with a regex fallback."""
    body = desc = ""
    free = True
    for raw in LDJSON.findall(page):
        try:
            for o in _walk(json.loads(raw.strip())):
                if o.get("articleBody") and not body:
                    body = clean(str(o["articleBody"]))
                if o.get("description") and not desc and isinstance(o["description"], str):
                    desc = clean(o["description"])
                if str(o.get("isAccessibleForFree", "true")).lower() == "false":
                    free = False
        except Exception:
            for key in ("articleBody", "description"):
                m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.){60,})"' % key, raw)
                if m:
                    try:
                        txt = clean(json.loads('"' + m.group(1) + '"'))
                    except Exception:
                        txt = clean(m.group(1))
                    if key == "articleBody" and not body:
                        body = txt
                    elif not desc:
                        desc = txt
    return body, desc, free


def extract(page):
    """page HTML -> {"lead": article paragraphs, "desc": description/teaser, "paywalled": bool}"""
    ld_body, ld_desc, free = _ld(page)
    wall = (not free) or bool(PAYWALL_TEXT.search(clean(page[:200000])[:60000]))
    m = ART_BLOCK.search(page)
    scope = DROP.sub(" ", m.group(2) if m and words(clean(m.group(2))) > 80 else page)   # prefer the <article> block
    paras = [clean(p) for p in P_TAG.findall(scope)]
    paras = [p for p in paras if words(p) >= 8 and not NOISE.search(p)]
    lead = " ".join(paras[:10])[:5000]
    if words(lead) < 40 and ld_body:
        lead = ld_body[:5000]
    if words(lead) < 40:
        blocks = [clean(b) for b in DIVTXT.findall(scope)]
        blocks = [b for b in blocks if words(b) >= 20 and not NOISE.search(b)]
        lead = (lead + " " + " ".join(blocks[:6])).strip()[:5000]
    desc = ""
    for tag in META.findall(page):
        mm = CONTENT.search(tag)
        if mm:
            desc = clean(mm.group(1)); break
    if words(ld_desc) > words(desc):
        desc = ld_desc
    return {"lead": lead, "desc": desc, "paywalled": wall}


def _compose(ex):
    """lead + description without duplicating the description when the lead already starts with it."""
    lead, desc = ex["lead"], ex["desc"]
    if desc and desc[:50].lower() not in lead[:400].lower():
        return clean(f"{desc} {lead}")[:5000]
    return clean(lead or desc)[:5000]


# ── rungs 2-3: AMP and the Internet Archive ──────────────────────────────────
def amp_urls(url):
    p = urlsplit(url)
    base = url.split("#")[0]
    return [base.rstrip("/") + "/amp", base + ("&" if p.query else "?") + "amp=1", base + ("&" if p.query else "?") + "output=amp"]


def archive_url(url):
    try:
        _, txt = get("https://archive.org/wayback/available?url=" + quote(url, safe=""), timeout=12)
        snap = (json.loads(txt).get("archived_snapshots") or {}).get("closest") or {}
        return snap.get("url", "") if snap.get("available") else ""
    except Exception:
        return ""


# ── rung 4: the same story at another publisher ──────────────────────────────
def _rss_items(xml_text):
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return []
    out = []
    for it in root.iter("item"):
        src = it.find("source")
        out.append({"title": clean(it.findtext("title") or ""), "link": (it.findtext("link") or "").strip(),
                    "source": clean(src.text) if src is not None and src.text else "",
                    "source_url": src.get("url", "") if src is not None else ""})
    return out


def real_url(link):
    """Bing News links carry the publisher URL in ?url= ; other links are returned unchanged."""
    q = parse_qs(urlsplit(link).query)
    if "url" in q and "bing.com" in link:
        return unquote(q["url"][0])
    return link


def search_alternates(title, lang="pl", skip_hosts=(), limit=6):
    """Candidate URLs for the same story at other publishers (best first)."""
    q = re.sub(r"\s+[-|–—]\s+[^-|–—]{2,40}$", "", title).strip()[:110]
    hl, gl = ("pl", "PL") if lang == "pl" else ("en", "US")
    feeds = [("bing", "https://www.bing.com/news/search?" + urlencode({"q": q, "format": "rss", "setlang": hl, "cc": gl})),
             ("google", f"https://news.google.com/rss/search?q={quote(chr(34) + q + chr(34))}&hl={hl}&gl={gl}&ceid={gl}:{hl}")]
    cands = []
    for kind, url in feeds:
        try:
            _, txt = get(url, timeout=12)
        except Exception:
            continue
        for it in _rss_items(txt):
            host = urlsplit(real_url(it["link"])).netloc.lower().replace("www.", "")
            if not it["link"] or any(h and h in host for h in skip_hosts) or PAID_HOSTS.search(real_url(it["link"])):
                continue
            sim = overlap(it["title"], title)
            if sim >= 0.45:
                cands.append((sim, kind != "google", it["link"]))     # direct links first when equally similar
        if len(cands) >= 3:
            break
    cands.sort(key=lambda c: (-c[0], not c[1]))
    seen, out = set(), []
    for _, _, link in cands:
        if link not in seen:
            seen.add(link); out.append(link)
    return out[:limit]


# ── the ladder ───────────────────────────────────────────────────────────────
def _try_page(url, title):
    """(text, paywalled, teaser, final_url) from one URL. text is '' unless it is usable article text."""
    final, page = get(url)
    ex = extract(page)
    text = _compose(ex)
    ok = words(text) >= MIN_WORDS and about(text, title)
    if ok and ex["paywalled"] and words(ex["lead"]) < MIN_WORDS:          # only the teaser was visible
        ok = False
    teaser = ex["desc"] if words(ex["desc"]) >= TEASER_WORDS and about(ex["desc"], title, 1) else ""
    return (text if ok else ""), ex["paywalled"], teaser, final


def read(url, title, lang="pl", rss_text="", skip_alternates=False, budget_s=40):
    """Ladder described in the module docstring. Never raises. Returns a dict (see module docstring)."""
    t0 = time.time()
    res = {"text": "", "url": url or "", "via": "", "paywalled": False, "basis": ""}
    teaser, host = "", urlsplit(url or "").netloc.lower().replace("www.", "")

    def done(text, u, via, basis="article"):
        res.update(text=text, url=u or res["url"], via=via, basis=basis)
        return res

    if gn_id(url):                                                      # undecoded Google News link
        url = resolve(url)
        res["url"], host = url or res["url"], urlsplit(url or "").netloc.lower().replace("www.", "")
    if url and not gn_id(url):                                          # rung 1 (also gives the teaser of paywalled pages)
        try:
            text, wall, teaser, final = _try_page(url, title)
            res["paywalled"] = wall
            if text:
                return done(text, final, "publisher")
        except Exception:
            pass
    if url and not gn_id(url):                                          # rung 2 (AMP) - also tried for paywalled pages
        for a in amp_urls(url)[:2]:
            if time.time() - t0 > budget_s:
                break
            try:
                text, wall, t2, final = _try_page(a, title)
                if text:
                    return done(text, url, "amp")
                teaser = teaser or t2
            except Exception:
                continue
        if time.time() - t0 < budget_s:                                 # rung 3
            snap = archive_url(url)
            if snap:
                try:
                    text, wall, t2, final = _try_page(snap, title)
                    if text:
                        return done(text, url, "archive")
                    teaser = teaser or t2
                except Exception:
                    pass
    if not skip_alternates and time.time() - t0 < budget_s:             # rung 4
        for link in search_alternates(title, lang, skip_hosts=(host,)):
            if time.time() - t0 > budget_s:
                break
            try:
                target = resolve(real_url(link))
                if not target or gn_id(target):
                    continue
                text, wall, t2, final = _try_page(target, title)
                if text and not wall:
                    res["alt_url"] = final
                    return done(text, url if url and not gn_id(url) else final, "alternate-source")
                teaser = teaser or t2
            except Exception:
                continue
    teaser = teaser or (rss_text if words(rss_text) >= TEASER_WORDS and about(rss_text, title, 1) else "")   # rung 5
    if teaser:
        return done(teaser, res["url"], "teaser", "teaser")
    return res


# ── extractive summary (used only when no AI is available) ───────────────────
def extractive_summary(text, title, target=75, maximum=110):
    """4-5 sentences (~60-100 words) made only of sentences found in the text."""
    pool = []
    for s in sentences(text):
        if words(s) < 7 or NOISE.search(s) or overlap(s, title) > 0.85:
            continue
        if any(overlap(s, p) > 0.6 for p in pool):
            continue
        pool.append(s)
    out, n = [], 0
    for s in pool:
        w = words(s)
        if len(out) >= 5 or n >= target or (n and n + w > maximum):
            break
        out.append(s if re.search(r"[.!?…]$", s) else s + ".")
        n += w
    if not out and pool:
        out = [" ".join(pool[0].split()[:maximum]).rstrip(",;:") + "…"]
    return " ".join(out)
