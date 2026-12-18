"""Poland Power Pulse - enrich_signals.py v2.2

v2.2 (18 Dec 2026): EVERY item gets a summary. Article text is also read from JSON-LD and plain-text blocks;
  when an article still cannot be read, a clearly labelled headline-based summary is shown and the article
  is retried on the next runs (up to 5 times), replacing it with a real 5-6 line summary when possible.

v2.1 (18 Dec 2026): articles are read 8 at a time in parallel and the step runs 12 minutes, so far more
  Polish items get a 5-6 line English summary per run; free-translator calls retry on errors.

Previous: enrich_signals.py v2.0 (stdlib only, no pip installs).

Runs after feed_fetcher.py. For every live item in data/signals.json it writes an English summary of
5-6 lines (about 70-110 words) taken from the ORIGINAL article, and translates Polish text into English.

v2.0 (18 Dec 2026)
  - SUMMARIES FOR GOOGLE NEWS ITEMS: most items (all 2020+ history items and the expanded-scope searches)
    come from Google News, whose feed has no article text. The Google News link is now resolved to the
    publisher's own article, the article lead is read, and a 5-6 line summary is written from it.
    The resolved article link replaces the Google redirect (article_url), so "Open original source" goes
    straight to the publisher.
  - TRANSLATION: Polish headlines and summaries are translated into English (Azure AI Translator when the
    AZURE_TRANSLATOR_KEY secret is set; otherwise the free Google Translate web endpoint). The Polish text
    is kept in title_pl / summary_pl.
  - Time-boxed: works newest-first for up to PPP_ENRICH_MINUTES (default 7) per run; the rest continues on
    the next run. Items whose article cannot be opened are retried up to 3 times.
  - Also writes, as before: source_text, change (+ change_src), capacity_text, delay_text.
Headlines, dates and item ids are never changed. Summaries only contain sentences from the article."""
import base64, json, os, re, html, time, urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

DATA = Path(__file__).resolve().parent.parent / "data" / "signals.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0 Safari/537.36 PolandPowerPulse/12",
      "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
      "Accept-Language": "pl,en;q=0.8"}
TIMEOUT, PAUSE = 15, 0.5
BUDGET = float(os.environ.get("PPP_ENRICH_MINUTES") or "12") * 60
WORKERS = int(os.environ.get("PPP_ENRICH_WORKERS") or "8")          # v2.1: parallel article reads
MAX_TRIES = 5                                         # v2.2: article retries before giving up
SUM_MIN, SUM_TARGET, SUM_MAX = 45, 75, 115           # words: 5-6 lines in the News Feed
T0 = time.time()

# ── text helpers ────────────────────────────────────────────────────────────
P_TAG = re.compile(r"<p\b[^>]*>(.*?)</p>", re.I | re.S)
DROP = re.compile(r"<(script|style|nav|header|footer|aside|form|noscript|figure|figcaption)\b.*?</\1>", re.I | re.S)
META = re.compile(r'<meta\b[^>]*(?:property|name)\s*=\s*["\'](?:og:description|description|twitter:description)["\'][^>]*>', re.I)
CONTENT = re.compile(r'content\s*=\s*["\']([^"\']{40,})["\']', re.I)
NOISE = re.compile(r"cookie|subscribe|newsletter|zaloguj|log in|sign up|all rights reserved|udostępnij|share this|"
                   r"czytaj także|czytaj też|read also|read more|advertis|reklama|prenumerat|polub nas|follow us|"
                   r"zdjęcie:|photo:|fot\.|źródło:|source:|©|javascript|przeglądark|browser", re.I)
NUM = r"(\d{1,3}(?:[ ,]\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)"
CAP = re.compile(NUM + r"\s?(GW|MWe|MWp|MWac|MWt|MW)\b(?:\s?/\s?" + NUM + r"\s?(GWh|MWh))?", re.I)
CAP_BAD = re.compile(r"(PLN|zł|EUR|€|\$|per|/kW|capacity (market|auction)|aukcj)\s*$", re.I)
DELAY = re.compile(r"\b(delay|postpon|slip|pushed back|moved to|now expected|opóźni|przesunię)\w*", re.I)
DATEW = re.compile(r"\b((?:Q[1-4]|H[12])\s?20\d\d|(?:January|February|March|April|May|June|July|August|September|"
                   r"October|November|December)\s+20\d\d|20[2-4]\d)\b")
STRONG = re.compile(r"\b(sign|award|select|acquir|sell|sold|buy|start|begin|complet|commission|approv|adopt|"
                    r"launch|secur|reach|deliver|install|win|won|order|financ|decid|podpisa|rozpocz|zakończ|wybra)\w*", re.I)


def clean(t):
    t = html.unescape(html.unescape(re.sub(r"<[^>]+>", " ", t or "")))
    return re.sub(r"\s+", " ", t).strip()


def words(t):
    return len(str(t or "").split())


def sentences(t):
    t = re.sub(r"\b(ok|np|tzw|ul|mln|mld|tys|r|nr|godz|Inc|Ltd|Co|Corp|No|St|Mr|Dr|approx|vs)\.(?=\s)", r"\1§", t or "")
    return [s.replace("§", ".").strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ0-9\"„(])", t) if s.strip()]


def wset(t):
    return set(re.findall(r"\w{4,}", (t or "").lower()))


def overlap(a, b):
    A, B = wset(a), wset(b)
    return len(A & B) / max(1, len(A | B))


def get(url, data=None, headers=None):
    h = dict(UA, **(headers or {}))
    req = urllib.request.Request(url, data=data, headers=h)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read(3_000_000)
        return r.geturl(), raw.decode(r.headers.get_content_charset() or "utf-8", errors="replace")


# ── 1. resolve a Google News link to the publisher's article ────────────────
def gn_id(url):
    p = urlsplit(url or "")
    if p.netloc.lower().endswith("news.google.com"):
        parts = [x for x in p.path.split("/") if x]
        if len(parts) >= 2 and parts[-2] in ("articles", "read"):
            return parts[-1]
    return ""


def gn_decode_old(aid):
    """Older Google News ids carry the article URL inside the base64 text."""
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
    """Newer ids: read the signature from the article page, then ask Google's batchexecute endpoint."""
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
    aid = gn_id(url)
    if not aid:
        return url
    u = gn_decode_old(aid)
    if u:
        return u
    try:
        return gn_decode_new(aid) or ""
    except Exception as e:
        print(f"  GOOGLE-LINK not resolved: {str(e)[:70]}")
        return ""


# ── 2. read the article ─────────────────────────────────────────────────────
LDJSON = re.compile(r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>', re.I | re.S)
DIVTXT = re.compile(r"<(?:div|section|article)\b[^>]*>([^<]{120,})", re.I)


def _ld_text(page):
    """v2.2: many Polish news sites keep the article text / lead in JSON-LD (articleBody, description)."""
    body = desc = ""
    for raw in LDJSON.findall(page):
        for key in ("articleBody", "description"):
            m = re.search(r'"%s"\s*:\s*"((?:[^"\\]|\\.){60,})"' % key, raw)
            if m:
                try:
                    txt = clean(json.loads('"' + m.group(1) + '"'))
                except Exception:
                    txt = clean(m.group(1))
                if key == "articleBody" and not body:
                    body = txt
                elif key == "description" and not desc:
                    desc = txt
    return body, desc


def article(page):
    ld_body, ld_desc = _ld_text(page)
    page = DROP.sub(" ", page)
    paras = [clean(p) for p in P_TAG.findall(page)]
    paras = [p for p in paras if words(p) >= 10 and not NOISE.search(p)]
    lead = " ".join(paras[:8])[:4000]
    if words(lead) < 40 and ld_body:                  # v2.2: JSON-LD article text
        lead = ld_body[:4000]
    if words(lead) < 40:                              # v2.2: plain-text blocks when the site uses no <p>
        blocks = [clean(b) for b in DIVTXT.findall(page)]
        blocks = [b for b in blocks if words(b) >= 20 and not NOISE.search(b)]
        lead = (lead + " " + " ".join(blocks[:6])).strip()[:4000]
    desc = ""
    for tag in META.findall(page):
        m = CONTENT.search(tag)
        if m:
            desc = clean(m.group(1)); break
    return lead, (desc if words(desc) >= words(ld_desc) else ld_desc)


def make_summary(lead, desc, title, rss=""):
    """5-6 lines (about 70-110 words) of whole sentences from the article; never invented text."""
    pool = []
    for src in (desc, lead, rss):
        for s in sentences(src):
            if words(s) < 6 or NOISE.search(s) or overlap(s, title) > 0.7:
                continue
            if any(overlap(s, p) > 0.6 for p in pool):
                continue
            pool.append(s)
    out, n = [], 0
    for s in pool:
        w = words(s)
        if n >= SUM_TARGET or (n and n + w > SUM_MAX):
            break
        if not n and w > SUM_MAX:                     # one very long first sentence: cut at a clause
            s = " ".join(s.split()[:SUM_MAX]).rstrip(",;:") + "…"
            w = SUM_MAX
        out.append(s if re.search(r"[.!?…]$", s) else s + ".")
        n += w
    return " ".join(out), n


# ── 3. translation (Azure when the key is set, otherwise the free Google endpoint) ──
TR_KEY, TR_REGION = os.environ.get("AZURE_TRANSLATOR_KEY", ""), os.environ.get("AZURE_TRANSLATOR_REGION", "")
FREE_TR = (os.environ.get("PPP_FREE_TRANSLATE") or "on").lower() not in ("off", "0", "no", "false")
_azure_ok = bool(TR_KEY)


def _azure(texts):
    global _azure_ok
    if not _azure_ok:
        return None
    try:
        req = urllib.request.Request(
            "https://api.cognitive.microsofttranslator.com/translate?api-version=3.0&from=pl&to=en",
            data=json.dumps([{"Text": t} for t in texts]).encode(),
            headers={"Ocp-Apim-Subscription-Key": TR_KEY, "Ocp-Apim-Subscription-Region": TR_REGION,
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as r:
            return [x["translations"][0]["text"] for x in json.loads(r.read())]
    except Exception as e:
        print(f"  AZURE TRANSLATE failed ({str(e)[:60]}) - switching to the free translator for this run")
        _azure_ok = False
        return None


def _free_one(text):
    out = []
    for chunk in _chunks(text, 1400):
        url = ("https://translate.googleapis.com/translate_a/single?client=gtx&sl=pl&tl=en&dt=t&q=" + quote(chunk))
        for attempt in range(3):
            try:
                _, body = get(url); break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(2 * (attempt + 1))
        data = json.loads(body)
        out.append("".join(seg[0] for seg in (data[0] or []) if seg and seg[0]))
        time.sleep(0.15)
    return " ".join(out).strip()


def _chunks(text, size):
    parts, cur = [], ""
    for s in sentences(text) or [text]:
        if cur and len(cur) + len(s) + 1 > size:
            parts.append(cur); cur = s
        else:
            cur = (cur + " " + s).strip()
    if cur:
        parts.append(cur)
    return parts


def translate(texts):
    texts = [t or "" for t in texts]
    res = _azure(texts) if TR_KEY else None
    if res:
        return res
    if not FREE_TR:
        return None
    try:
        return [_free_one(t) if t.strip() else "" for t in texts]
    except Exception as e:
        print(f"  FREE TRANSLATE failed: {str(e)[:80]}")
        return None


# ── 4. other fields (unchanged logic from v1) ───────────────────────────────
def best_change(text, title):
    best, score = "", -1
    for s in sentences(text)[:6]:
        w = words(s)
        if not 8 <= w <= 40:
            continue
        sc = (2 if STRONG.search(s) else 0) + (1 if re.search(r"\d", s) else 0) - (3 if overlap(s, title) > 0.8 else 0)
        if sc > score:
            best, score = s, sc
    return best


def capacity(text):
    out = []
    for m in CAP.finditer(text):
        if CAP_BAD.search(text[max(0, m.start() - 14):m.start()]):
            continue
        v = re.sub(r"\s*/\s*", " / ", m.group(0).strip())
        if v not in out:
            out.append(v)
    return " · ".join(out[:3])


def delay(text):
    for s in sentences(text):
        if DELAY.search(s):
            ds = DATEW.findall(s)
            if len(ds) >= 2:
                return f"from {ds[0]} to {ds[-1]}"
    return ""


# ── 5. one item ─────────────────────────────────────────────────────────────
def is_polish(s):
    return s.get("lang") == "pl"


SECTION_NAMES = {"A": "policy & market design", "B": "thermal generation & nuclear", "C": "storage & renewables",
                 "D": "company & transaction signals", "E": "infrastructure & system development",
                 "F": "demand & flexibility", "G": "competitiveness & just transition",
                 "H": "market data & system operations", "I": "adjacent sectors affecting power"}
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def headline_summary(s):
    """v2.2: used ONLY when the publisher's article cannot be read. Built from facts already in the item
    (headline, publisher, date, scope, companies) - nothing is invented - and clearly labelled."""
    title = re.sub(r"\s+", " ", s.get("title") or "").strip().rstrip(".")
    pub = s.get("publisher") or "The source"
    d = s.get("date") or ""
    try:
        y, m, dd = d.split("-"); when = f" on {int(dd)} {MONTHS[int(m) - 1]} {y}"
    except Exception:
        when = ""
    secs = [SECTION_NAMES[x] for x in (s.get("scope_sections") or []) if x in SECTION_NAMES]
    cos = [c for c in (s.get("cos") or []) if c and c != "ALL"]
    parts = [f"{pub} reported{when}: {title}."]
    if secs or cos:
        t = "The item relates to " + (" and ".join(secs[:2]) if secs else "the Polish power sector")
        t += (f", with {', '.join(cos[:3])} named in the headline." if cos else ".")
        parts.append(t[0].upper() + t[1:])
    parts.append("The full article could not be read automatically, so this summary is based on the headline; "
                 "open the original source for details.")
    return " ".join(parts)


def needs_work(s):
    if s.get("summary_method") in ("article", "unavailable"):
        return is_polish(s) and not s.get("translated")
    return True                                       # includes "headline" items: article retried next run


def fill_missing_summaries(sigs):
    """v2.2: every item shows a summary. Items without an article summary get (or refresh) the headline-based one."""
    n = 0
    for s in sigs:
        if s.get("summary_method") == "article" and s.get("summary"):
            continue
        if not s.get("summary") or s.get("summary_method") in ("headline", "unavailable"):
            if s.get("summary_method") != "unavailable" or not s.get("summary") or s.get("summary_src") == "headline":
                s["summary"] = headline_summary(s)
                s["summary_src"] = "headline"
                if s.get("summary_method") != "unavailable":
                    s["summary_method"] = "headline"
                n += 1
    return n


def enrich(s):
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    title_orig = s.get("title_pl") or s.get("title") or ""
    link0 = (s.get("links") or [{}])[0].get("url", "")
    url = s.get("article_url") or resolve(link0)
    lead = desc = ""
    if url:
        try:
            final, page = get(url)
            url = final
            lead, desc = article(page)
        except Exception as e:
            print(f"  SKIP {url[:80]}: {str(e)[:60]}")
    if url and url != link0 and not gn_id(url):
        s["article_url"] = url
        s["links"][0]["url"] = url                      # "Open original source" goes to the publisher
    rss = "" if s.get("summary_src") == "headline" else (s.get("summary_pl") or s.get("summary") or "")
    summ, n = make_summary(lead, desc, title_orig, rss)
    ok = n >= 25
    if ok:
        if is_polish(s):
            s["summary_pl"] = summ                      # Polish article text; English set by translation below
            s["summary"] = summ
        else:
            s["summary"] = summ
        s["summary_method"], s["summary_src"] = "article", url
    else:
        s["sum_tries"] = s.get("sum_tries", 0) + 1
        if s["sum_tries"] >= MAX_TRIES:
            s["summary_method"] = "unavailable"
    # translation of Polish items: headline + summary
    if is_polish(s):
        pl_title = s.get("title_pl") or s.get("title", "")
        pl_sum = s.get("summary_pl") if ok else ("" if s.get("summary_src") == "headline" else (s.get("summary_pl") or s.get("summary") or ""))
        need_title = not s.get("translated")
        res = translate(([pl_title] if need_title else []) + [pl_sum or ""])
        if res:
            if need_title:
                s["title_pl"], s["title"] = pl_title, res[0] or pl_title
                res = res[1:]
            if pl_sum and res and res[0]:
                s["summary_pl"], s["summary"] = pl_sum, res[0]
            s["translated"] = True
            s.pop("tr_pending", None)
    # what changed / capacity / delay (only once)
    if lead and not s.get("source_text"):
        s["source_text"] = lead[:2500]
        if not is_polish(s):
            ch = best_change(lead, title_orig)
            if ch:
                s["change"], s["change_src"] = ch, url
        cap = capacity(lead)
        if cap:
            s["capacity_text"] = cap
            s["capacity_src"] = [{"label": s.get("publisher", "Source"), "url": url, "type": "press"}]
        dl = delay(lead)
        if dl:
            s["delay_text"] = dl
            s["delay_src"] = [{"label": s.get("publisher", "Source"), "url": url, "type": "press"}]
    if is_polish(s) and s.get("summary") and s.get("translated") and not s.get("change_src"):
        first = sentences(s["summary"])[:1]
        if first and 6 <= words(first[0]) <= 35:
            s["change"] = first[0]
    s["enriched_at"] = stamp
    return ok


def main():
    if not DATA.exists():
        print("No data/signals.json - run feed_fetcher.py first"); return
    doc = json.loads(DATA.read_text(encoding="utf-8"))
    sigs = doc.get("signals", [])
    todo = [s for s in sigs if needs_work(s)]
    # items with no summary first, then untranslated Polish, then newest first
    todo.sort(key=lambda s: (bool(s.get("summary")) and words(s.get("summary")) >= 40,
                             not (is_polish(s) and not s.get("translated")), [-ord(c) for c in s.get("date", "")]))
    print(f"Translation: {'Azure AI Translator' if TR_KEY else ('free Google endpoint' if FREE_TR else 'OFF')} · "
          f"{len(todo)} items need a summary or translation")
    done = summ = 0
    # v2.1: 8 articles are read in parallel (was one at a time) -> about 6-8x more summaries per run
    from concurrent.futures import ThreadPoolExecutor

    def safe(x):
        try:
            return 1 if enrich(x) else 0
        except Exception as e:
            print(f"  ERROR {x.get('id')}: {str(e)[:80]}")
            return 0

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for i in range(0, len(todo), WORKERS * 4):
            if time.time() - T0 > BUDGET:
                break
            wave = todo[i:i + WORKERS * 4]
            summ += sum(ex.map(safe, wave))
            done += len(wave)
            tmp = DATA.with_suffix(".json.tmp")            # save progress after every wave
            tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(DATA)
    filled = fill_missing_summaries(sigs)              # v2.2: no item is left without a summary
    tmp = DATA.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(DATA)
    print(f"Headline-based summaries written/refreshed: {filled} (articles retried on the next runs)")
    have = sum(1 for s in sigs if s.get("summary_method") == "article" or words(s.get("summary")) >= 40)
    pl_left = sum(1 for s in sigs if is_polish(s) and not s.get("translated"))
    print(f"Enriched {done} items this run ({summ} new article summaries) · "
          f"{max(0, len(todo) - done)} waiting for the next run")
    print(f"Items with a summary: {sum(1 for s in sigs if s.get('summary'))}/{len(sigs)} · article-based: "
          f"{sum(1 for s in sigs if s.get('summary_method') == 'article')}")
    print(f"Summaries in feed: {have}/{len(sigs)} items · Polish items still untranslated: {pl_left}")


if __name__ == "__main__":
    main()
