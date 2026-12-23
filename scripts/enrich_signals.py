"""Poland Power Pulse - enrich_signals.py v3.0 (18 Dec 2026, stdlib only)

Runs after feed_fetcher.py. For every item in data/signals.json it
  1. reads the ORIGINAL ARTICLE through article_reader.py (publisher page -> AMP -> Internet Archive -> the same story
     at another free publisher -> page teaser), so paywalled and "unreadable" items still get text,
  2. stores that text (source_text, article_url, source_via, source_basis) for ai_rewrite.py,
  3. writes a 4-5 sentence extractive summary and translates Polish headline + summary into English
     (translator.py: several providers, every answer verified to be English),
  4. extracts capacity / delay / "what changed" facts as before.
v3.0 changes (the 4 reported problems)
  - NO MORE "could not be read" FILLER: an item without a real summary is marked summary_status = "pending"
    (retried, newest first) and later "unavailable"; the dashboard never shows a headline-derived stand-in.
  - Items are processed in this order: new and untranslated first, then newest first; each run works for
    PPP_ENRICH_MINUTES (12) with PPP_ENRICH_WORKERS (8) parallel readers.
  - Translation never marks an item "translated" unless the result is verified English.
summary_status: "ready" (real summary, English) | "thin" (only the page teaser was available) | "pending" | "unavailable"
"""
import json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import article_reader as ar
import translator as tr
from scope import looks_polish
from article_reader import get, resolve, gn_id, words, clean, sentences          # re-exported for older scripts

DATA = Path(__file__).resolve().parent.parent / "data" / "signals.json"
BUDGET = float(os.environ.get("PPP_ENRICH_MINUTES") or "12") * 60
WORKERS = int(os.environ.get("PPP_ENRICH_WORKERS") or "8")
MAX_TRIES = 4                                          # reads before an item is marked "unavailable"
RETRY_UNAVAILABLE_AFTER = timedelta(days=3)
SUM_MIN_WORDS = 35                                     # a "ready" summary has at least this many words
T0 = time.time()

NUM = r"(\d{1,3}(?:[ ,]\d{3})+(?:\.\d+)?|\d+(?:[.,]\d+)?)"
CAP = re.compile(NUM + r"\s?(GW|MWe|MWp|MWac|MWt|MW)\b(?:\s?/\s?" + NUM + r"\s?(GWh|MWh))?", re.I)
CAP_BAD = re.compile(r"(PLN|zł|EUR|€|\$|per|/kW|capacity (market|auction)|aukcj)\s*$", re.I)
DELAY = re.compile(r"\b(delay|postpon|slip|pushed back|moved to|now expected|opóźni|przesunię)\w*", re.I)
DATEW = re.compile(r"\b((?:Q[1-4]|H[12])\s?20\d\d|(?:January|February|March|April|May|June|July|August|September|"
                   r"October|November|December)\s+20\d\d|20[2-4]\d)\b")
STRONG = re.compile(r"\b(sign|award|select|acquir|sell|sold|buy|start|begin|complet|commission|approv|adopt|"
                    r"launch|secur|reach|deliver|install|win|won|order|financ|decid|podpisa|rozpocz|zakończ|wybra)\w*", re.I)


# ── facts (unchanged logic from v2) ──────────────────────────────────────────
def best_change(text, title):
    best, score = "", -1
    for s in sentences(text)[:6]:
        w = words(s)
        if not 8 <= w <= 40:
            continue
        sc = (2 if STRONG.search(s) else 0) + (1 if re.search(r"\d", s) else 0) - (3 if ar.overlap(s, title) > 0.8 else 0)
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


# ── status ───────────────────────────────────────────────────────────────────
def is_polish(s):
    return s.get("lang") == "pl"


def status_of(s):
    """Recomputes summary_status from what the item really contains."""
    summ = s.get("summary") or ""
    if s.get("summary_method") in ("ai", "article", "extract", "alternate-source") and words(summ) >= SUM_MIN_WORDS and not looks_polish(summ):
        return "thin" if s.get("source_basis") == "teaser" else "ready"
    if words(s.get("summary_pl") or "") >= SUM_MIN_WORDS:   # article was read, only the English translation is missing
        return "pending"
    return "unavailable" if s.get("summary_status") == "unavailable" else "pending"


def needs_work(s, now):
    if is_polish(s) and not s.get("translated"):
        return True
    st = status_of(s)
    if st == "ready":
        return False
    if st == "thin":                                   # teaser only: try again for the full text a few times
        return s.get("sum_tries", 0) < MAX_TRIES and not s.get("source_text_full")
    if st == "unavailable":
        try:
            last = datetime.fromisoformat(s.get("enriched_at", "2000-01-01T00:00:00+00:00"))
        except ValueError:
            return True
        return now - last > RETRY_UNAVAILABLE_AFTER and s.get("sum_tries", 0) < MAX_TRIES * 2
    return True


# ── one item ─────────────────────────────────────────────────────────────────
def enrich(s, read=ar.read, translate=tr.translate):
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    title_orig = s.get("title_pl") or s.get("title") or ""
    link0 = (s.get("links") or [{}])[0].get("url", "")
    url = s.get("article_url") or link0
    rss = "" if s.get("summary_src") == "headline" else (s.get("summary_pl") or s.get("summary") or "")
    text = s.get("source_text") or ""
    # 1. article text (only when we do not have a usable one yet)
    if words(text) < ar.MIN_WORDS or s.get("source_basis") == "teaser":
        r = read(url, title_orig, s.get("lang", "pl"), rss)
        if r["text"] and (words(r["text"]) > words(text)):
            text = r["text"]
            s["source_text"] = text[:3000]
            s["source_basis"] = r["basis"]
            s["source_via"] = r["via"]
            if r["basis"] == "article":
                s["source_text_full"] = True
        if r.get("paywalled"):
            s["paywalled"] = True
        final = r.get("url") or ""
        if final and not gn_id(final) and final != link0 and s.get("links"):
            s["article_url"] = final                   # "Open original source" goes to the publisher, not Google
            s["links"][0]["url"] = final
        if r.get("alt_url"):
            s["alt_url"] = r["alt_url"]                # where the text came from when the original was paywalled
    # 2. extractive summary (the AI step replaces it with a rephrased one when it runs)
    if words(text) >= ar.TEASER_WORDS and s.get("summary_method") not in ("ai",):
        summ = ar.extractive_summary(text, title_orig)
        if words(summ) >= (SUM_MIN_WORDS if s.get("source_basis") != "teaser" else 18):
            if is_polish(s):
                s["summary_pl"] = summ
            else:
                s["summary"] = summ
            s["summary_method"] = "extract"
            s["summary_src"] = s.get("alt_url") or s.get("article_url") or link0
    # 3. translation (headline first - it is the part everybody sees)
    if is_polish(s):
        pl_title = s.get("title_pl") or s.get("title", "")
        if not s.get("translated"):
            res = translate([pl_title])
            if res and res[0]:
                s["title_pl"], s["title"], s["translated"] = pl_title, res[0], True
                s.pop("tr_pending", None)
        pl_sum = s.get("summary_pl") or ""
        if pl_sum and (not s.get("summary") or looks_polish(s["summary"]) or s["summary"] == pl_sum):
            res = translate([pl_sum])
            if res and res[0]:
                s["summary"] = res[0]
            else:
                s["summary"] = ""                      # never leave Polish text in the English field
    # 4. facts (once)
    if text and s.get("source_basis") == "article" and not s.get("facts_done"):
        if not is_polish(s):
            ch = best_change(text, title_orig)
            if ch:
                s["change"], s["change_src"] = ch, s.get("article_url") or link0
        cap = capacity(text)
        if cap:
            s["capacity_text"] = cap
            s["capacity_src"] = [{"label": s.get("publisher", "Source"), "url": s.get("article_url") or link0, "type": "press"}]
        dl = delay(text)
        if dl:
            s["delay_text"] = dl
            s["delay_src"] = [{"label": s.get("publisher", "Source"), "url": s.get("article_url") or link0, "type": "press"}]
        s["facts_done"] = True
    if is_polish(s) and s.get("summary") and s.get("translated") and not s.get("change_src"):
        first = sentences(s["summary"])[:1]
        if first and 6 <= words(first[0]) <= 35:
            s["change"] = first[0]
    # 5. status
    st = status_of(s)
    if st == "pending":
        s["sum_tries"] = s.get("sum_tries", 0) + 1
        if s["sum_tries"] >= MAX_TRIES:
            st = "unavailable"
    s["summary_status"] = st
    s["enriched_at"] = stamp
    return st in ("ready", "thin")


def mark_statuses(sigs):
    """Every item carries a truthful summary_status; Polish text never sits in the English fields."""
    for s in sigs:
        if is_polish(s) and not s.get("translated"):
            s["tr_pending"] = True
        if s.get("summary") and looks_polish(s["summary"]):
            s.setdefault("summary_pl", s["summary"]); s["summary"] = ""
        if s.get("summary_src") == "headline":          # filler written by enrich v2.2 - remove it
            s["summary"], s["summary_method"], s["summary_src"] = "", "", ""
        s["summary_status"] = status_of(s)


def main():
    if not DATA.exists():
        print("No data/signals.json - run feed_fetcher.py first"); return
    doc = json.loads(DATA.read_text(encoding="utf-8"))
    sigs = doc.get("signals", [])
    tr.set_deadline(T0 + BUDGET + 60)                   # a throttled translator can never stall the step
    mark_statuses(sigs)
    now = datetime.now(timezone.utc)
    todo = [s for s in sigs if needs_work(s, now)]
    todo.sort(key=lambda s: (not (is_polish(s) and not s.get("translated")), [-ord(c) for c in s.get("date", "")]))
    print(f"Translators: {tr.name() or 'NONE AVAILABLE'} · {len(todo)} items need an article read, a summary or a translation")
    done = ready = 0

    def safe(x):
        try:
            return 1 if enrich(x) else 0
        except Exception as e:
            print(f"  ERROR {x.get('id')}: {str(e)[:80]}")
            return 0

    def save():
        tmp = DATA.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(DATA)

    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        for i in range(0, len(todo), WORKERS * 4):
            if time.time() - T0 > BUDGET:
                break
            wave = todo[i:i + WORKERS * 4]
            ready += sum(ex.map(safe, wave))
            done += len(wave)
            save()
    mark_statuses(sigs)
    save()
    c = {k: sum(1 for s in sigs if s.get("summary_status") == k) for k in ("ready", "thin", "pending", "unavailable")}
    by = {}
    for s in sigs:
        if s.get("source_via"):
            by[s["source_via"]] = by.get(s["source_via"], 0) + 1
    pl_left = sum(1 for s in sigs if is_polish(s) and not s.get("translated"))
    print(f"Processed {done} items this run ({ready} now have a summary) · {max(0, len(todo) - done)} waiting for the next run")
    print(f"Summary status: {c} · article text found via: {by}")
    print(f"Polish items still untranslated: {pl_left} · translator stats: {tr.stats()}")


if __name__ == "__main__":
    main()
