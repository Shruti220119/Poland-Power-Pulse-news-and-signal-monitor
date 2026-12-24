"""Poland Power Pulse - ai_rewrite.py v2.0 (18 Dec 2026, stdlib only)

For every item in data/signals.json, from the ORIGINAL ARTICLE text (read by article_reader.py, including paywalled
items via archive / alternate publisher), ONE AI request does all of this:
  1. SCOPE JUDGE     - relevant = about POLAND and a concrete development inside the monitoring scope. Items judged
                       not relevant are removed and remembered (data/ai_rewrites.json -> _excluded); the fetcher
                       never re-adds them.
  2. HEADLINE        - a clear, rephrased English headline (the publisher headline stays in title / title_pl and is
                       shown under "Original headline" in the dashboard).
  3. TRANSLATION     - faithful English translation of a Polish headline.
  4. SUMMARY         - 4-5 sentence English summary written ONLY from the article text.
Providers (first one configured wins):
  ANTHROPIC_API_KEY  - Claude (model: PPP_ANTHROPIC_MODEL, default claude-haiku-5-5). Recommended: no daily cap, fast.
  GITHUB_TOKEN       - GitHub Models (free tier, ~150 requests a day per model: only a few hundred items per day).
Without any provider the rule-based scope test, extractive summaries and the translator chain still run, but
headlines are NOT rephrased and "unsure" items stay hidden.
Safety: numbers in a headline / summary must occur in the source text; summaries that are Polish, too short or too
long are rejected and retried; nothing is invented. Results are cached (data/ai_rewrites.json) and re-applied after
every feed refresh. Usage:  python scripts/ai_rewrite.py   |   python scripts/ai_rewrite.py --apply-only
"""
import json, os, re, sys, threading, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import article_reader as ar
import scope
from article_reader import words, clean

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "signals.json"
CACHE = ROOT / "data" / "ai_rewrites.json"
OVERRIDES = ROOT / "data" / "scope_overrides.json"        # optional analyst list: {"keep": [ids], "drop": [ids]}
ANTHROPIC_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "")
ANTHROPIC_MODEL = os.environ.get("PPP_ANTHROPIC_MODEL") or "claude-haiku-5-5"
GH_ENDPOINT = os.environ.get("PPP_AI_ENDPOINT") or "https://models.github.ai/inference/chat/completions"
GH_MODELS = [m.strip() for m in (os.environ.get("PPP_AI_MODELS") or
             "openai/gpt-4.1-mini,openai/gpt-4o-mini,openai/gpt-4.1-nano").split(",") if m.strip()]
BUDGET = float(os.environ.get("PPP_AI_MINUTES") or "25") * 60
MAX_CALLS = int(os.environ.get("PPP_AI_MAX_CALLS") or ("600" if ANTHROPIC_KEY else "140"))
BATCH = int(os.environ.get("PPP_AI_BATCH") or "4")        # items per request
THREADS = int(os.environ.get("PPP_AI_THREADS") or ("4" if ANTHROPIC_KEY else "1"))
PAUSE = float(os.environ.get("PPP_AI_PAUSE") or ("0.3" if ANTHROPIC_KEY else "4.5"))
ART_CHARS = 2400                                          # article text sent per item
MAX_TRIES = 3
T0 = time.time()
LOCK = threading.Lock()

SCOPE = """MONITORING SCOPE (Poland power sector):
A Policy & market design (energy law, RES/offshore acts, capacity market, CfDs, tariffs, price caps, ETS/CBAM, NECP)
B Thermal generation & nuclear (coal/lignite units, CCGT/OCGT, CHP, phase-outs, nuclear & SMR programmes)
C Storage & renewables (offshore/onshore wind, solar PV, BESS, pumped hydro, biomethane, hydrogen projects)
D Company & transaction signals (strategy, results, investments, M&A, financing, contracts awarded, leadership of power companies)
E Infrastructure & system development (transmission/distribution grids, grid connections, interconnectors, district heating)
F Demand & flexibility (data centres, electrification, EVs/charging, DSR, prosumers, smart meters)
G Competitiveness & just transition (coal mining, energy-intensive industry, energy poverty, coal regions)
H Market data & system operations (power prices, records, outages, balancing, security of supply, cyber)
I Adjacent sectors affecting power (gas/LNG, heat pumps, industry decarbonisation, green finance)"""

RULES = """You are the editor of a Poland power-sector news monitor. Work ONLY from the supplied text.
For EACH item decide "relevant":
  TRUE only if BOTH (a) the story is about POLAND - the Polish power/gas/heat sector, Polish companies, assets, regulators,
  government policy - or a foreign/EU development whose effect on Poland is stated in the text; AND (b) it reports a concrete
  development inside the monitoring scope.
  FALSE for: generic or global commentary, technology trends, other countries without a stated Polish impact, opinion without news,
  CSR/sponsorship, sport, culture, consumer how-to or product advice, job ads, retail fuel/refining/petrochemicals, transport, and
  anything where Poland or the power sector is incidental.
Give "reason" (max 12 words) and "scope" (letter A-I, or "" if not relevant).
For relevant items also return:
- "headline": rephrased ENGLISH headline, 8-14 words, factual and specific: actor first, then the concrete action, then asset/project and the key figure
  (MW, PLN/EUR, date) when stated. No clickbait, no questions, no quotation marks, no opinion. It must not simply repeat the original.
- "title_en": faithful English translation of the ORIGINAL headline (copy it if already English).
- "summary": ENGLISH, 4-5 sentences (60-100 words): what happened, who is involved, key numbers/dates, the stated next step or context.
  Neutral tone. Use ONLY facts in the text; never add figures, forecasts or implications that are not there. If "basis" is "teaser" the text is only
  the publisher's preview: write 2-3 sentences and nothing beyond it. If "basis" is "headline" return no summary.
Return JSON only: {"items":[{"id":"...","relevant":true,"scope":"C","reason":"...","headline":"...","title_en":"...","summary":"..."}]}"""

OVERRIDE_NOTE = "If an item has 'rule_verdict': 'keep', the rules already found it plausible - only mark it irrelevant when the text clearly fails (a) or (b)."


# ── cache / io ───────────────────────────────────────────────────────────────
def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save(path, obj):
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(path)


# ── providers ────────────────────────────────────────────────────────────────
WATCHDOG_GRACE = 240
DEADLINE = T0 + BUDGET + 90          # v2.1: no retry loop or wait may run past this - the job limit is 40 min, the default budget 25


def _check():
    if time.time() > DEADLINE:
        raise Stop("time budget reached - progress is saved, the next run continues")


class Stop(Exception):
    pass


def provider():
    return "anthropic" if ANTHROPIC_KEY else ("github" if GH_TOKEN and GH_MODELS else "")


def _json_items(txt):
    txt = re.sub(r"^```(?:json)?|```$", "", (txt or "").strip(), flags=re.M).strip()
    a, b = txt.find("{"), txt.rfind("}")
    return json.loads(txt[a:b + 1]).get("items", []) if a >= 0 and b > a else []


class Empty(Exception):
    """The server answered, but not with JSON (empty body, HTML page, proxy message)."""


def _post(url, headers, body, timeout=75):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8", "replace")
        status = r.status
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise Empty(f"HTTP {status}, body {len(raw)} chars: {raw[:160]!r}")


def _anthropic(system, payload):
    body = {"model": ANTHROPIC_MODEL, "max_tokens": 3500, "temperature": 0.2, "system": system,
            "messages": [{"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]}
    hdr = {"x-api-key": ANTHROPIC_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    for attempt in range(4):
        _check()
        try:
            out = _post("https://api.anthropic.com/v1/messages", hdr, body)
            return ANTHROPIC_MODEL, _json_items("".join(c.get("text", "") for c in out.get("content", [])))
        except urllib.error.HTTPError as e:
            info = e.read().decode("utf-8", "replace")[:200]
            if e.code in (401, 403):
                raise Stop(f"Anthropic API refused the key ({e.code}): {info}")
            if e.code == 400 and "credit" in info.lower():
                raise Stop(f"Anthropic API: {info}")
            wait = min(int(e.headers.get("retry-after") or 10 * (attempt + 1)), 60) if e.code in (429, 529, 503, 500) else 10
            print(f"  anthropic HTTP {e.code} - retry in {wait}s"); time.sleep(wait)
        except (json.JSONDecodeError, KeyError, Empty) as e:
            print(f"  anthropic: unreadable answer ({str(e)[:50]}) - batch skipped"); return ANTHROPIC_MODEL, []
        except Exception as e:
            print(f"  anthropic: network error {str(e)[:60]} - retry"); time.sleep(10)
    return ANTHROPIC_MODEL, []


GH_ENDPOINTS = [GH_ENDPOINT] + [e for e in ("https://models.github.ai/inference/chat/completions",
                                              "https://models.inference.ai.azure.com/chat/completions") if e != GH_ENDPOINT]
_GH = {"ep": 0, "json_mode": True, "empty": 0}


def _gh_headers():
    return {"Authorization": f"Bearer {GH_TOKEN}", "Content-Type": "application/json",
            "Accept": "application/vnd.github+json, application/json", "X-GitHub-Api-Version": "2022-11-28"}


def _github(system, payload):
    while GH_MODELS:
        _check()
        model = GH_MODELS[0]
        body = {"model": model, "temperature": 0.2, "max_tokens": 3500,
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]}
        if _GH["json_mode"]:
            body["response_format"] = {"type": "json_object"}
        try:
            out = _post(GH_ENDPOINTS[_GH["ep"]], _gh_headers(), body, 90)
            txt = (out.get("choices") or [{}])[0].get("message", {}).get("content") or ""
            if not txt.strip():
                raise Empty(f"JSON answer without text: {json.dumps(out)[:160]}")
            _GH["empty"] = 0
            return model, _json_items(txt)
        except Empty as e:
            _GH["empty"] += 1
            print(f"  {model}: empty/unreadable reply ({e})")
            # change one thing at a time: first drop JSON mode, then try the other endpoint
            if _GH["empty"] == 2 and _GH["json_mode"]:
                _GH["json_mode"] = False; print("  -> retrying without JSON mode")
            elif _GH["empty"] == 4 and _GH["ep"] + 1 < len(GH_ENDPOINTS):
                _GH["ep"] += 1; print(f"  -> switching endpoint to {GH_ENDPOINTS[_GH['ep']]}")
            elif _GH["empty"] >= 6:
                raise Stop("GitHub Models keeps returning empty answers - stopping instead of wasting the run. "
                           "Check the lines above, or add ANTHROPIC_API_KEY.")
            time.sleep(3)
            return model, []
        except urllib.error.HTTPError as e:
            info = e.read().decode("utf-8", "replace")[:200]
            if e.code in (401, 403) and "rate" not in info.lower():
                raise Stop(f"GitHub Models refused access ({e.code}): check 'permissions: models: read'. {info}")
            if e.code == 429:
                wait = int(e.headers.get("retry-after") or "60")
                if "Day" in (e.headers.get("x-ratelimit-type") or "") or wait > 120:
                    print(f"  {model}: daily limit reached - switching model"); GH_MODELS.pop(0); continue
                print(f"  {model}: busy, waiting {wait}s"); time.sleep(min(wait, 90)); continue
            if e.code in (400, 404, 422):
                print(f"  {model}: HTTP {e.code} {info[:120]!r}")
                if e.code == 400 and _GH["json_mode"]:
                    _GH["json_mode"] = False; print("  -> retrying without JSON mode"); continue
                print(f"  {model}: not usable - switching model"); GH_MODELS.pop(0); continue
            print(f"  {model}: HTTP {e.code} - retry in 20s"); time.sleep(20)
        except (json.JSONDecodeError, KeyError) as e:
            print(f"  {model}: unreadable answer ({str(e)[:50]}) - batch skipped"); return model, []
        except Exception as e:
            print(f"  {model}: network error {str(e)[:60]} - retry in 15s"); time.sleep(15)
    raise Stop("All GitHub Models reached their daily limit - the rest continues on the next run.")


def call_ai(system, payload):
    return (_anthropic if ANTHROPIC_KEY else _github)(system, payload)


# ── validation: never accept invented numbers or malformed text ──────────────
NUMS = re.compile(r"\d+(?:[.,]\d+)?")


def _norm(n):
    n = n.replace(",", ".")
    return n.rstrip("0").rstrip(".") if "." in n else n


def nums(t):
    return {_norm(n) for n in NUMS.findall(t or "")}


def invented(t, src):
    """Figures that matter (decimals and numbers of 3+ digits, e.g. 1.2, 200, 2028) that do not occur in the source text."""
    have = nums(src)
    return {n for n in nums(t) if n not in have and ("." in n or len(n) >= 3)}


def good_head(h, src):
    return bool(h) and 4 <= words(h) <= 22 and not invented(h, src) and not scope.looks_polish(h) \
        and not re.search(r"\b(high|medium|low)\b\s*$", h, re.I)


def good_sum(t, src, basis="article"):
    lo = 35 if basis == "article" else 15
    return bool(t) and lo <= words(t) <= 150 and not invented(t, src) and not scope.looks_polish(t)


# ── applying a result to an item ─────────────────────────────────────────────
def apply(s, r):
    """Write one cached result into the item (safe to repeat after every feed refresh)."""
    if r.get("headline"):
        s["display_title"] = r["headline"]; s["display_method"] = "ai"
    if s.get("lang") == "pl" and r.get("title_en"):
        s["title_pl"] = s.get("title_pl") or s.get("title", "")
        s["title"] = r["title_en"]
        s["translated"] = True
        s.pop("tr_pending", None)
    if r.get("summary"):
        if s.get("lang") == "pl" and s.get("summary") and not s.get("summary_pl") and scope.looks_polish(s["summary"]):
            s["summary_pl"] = s["summary"]
        s["summary"] = r["summary"]
        s["summary_method"] = "ai"
        s["summary_ai"] = r.get("model", "ai")
        s["summary_src"] = r.get("src") or s.get("summary_src") or ""
        s["summary_status"] = "thin" if r.get("basis") == "teaser" else "ready"
        s.pop("sum_tries", None)
    if r.get("scope"):
        s["scope_sections_ai"] = r["scope"]
    s["scope_status"], s["scope_by"] = "keep", "ai"


# ── scope pre-check (rules) ──────────────────────────────────────────────────
def rule_scope(s):
    v, why = scope.judge_item(s)
    return v, why


def apply_exclusions(doc, excluded, keep_ids):
    before = len(doc["signals"])
    doc["signals"] = [s for s in doc["signals"] if s["id"] in keep_ids or s["id"] not in excluded]
    return before - len(doc["signals"])


# ── main ─────────────────────────────────────────────────────────────────────
def ensure_text(s):
    """Article text for the AI: stored text, else the full reader ladder. Returns (text, basis, url)."""
    txt = clean(s.get("source_text") or "")
    basis = s.get("source_basis") or ("article" if words(txt) >= ar.MIN_WORDS else "")
    if words(txt) >= ar.MIN_WORDS and basis != "teaser":
        return txt[:ART_CHARS], "article", s.get("article_url") or ""
    link0 = (s.get("links") or [{}])[0].get("url", "")
    r = ar.read(s.get("article_url") or link0, s.get("title_pl") or s.get("title", ""), s.get("lang", "pl"),
                s.get("summary_pl") or s.get("summary") or "")
    if r["text"]:
        s["source_text"], s["source_basis"], s["source_via"] = r["text"][:3000], r["basis"], r["via"]
        if r.get("alt_url"):
            s["alt_url"] = r["alt_url"]
        if r.get("url") and not ar.gn_id(r["url"]) and s.get("links"):
            s["article_url"] = r["url"]; s["links"][0]["url"] = r["url"]
        return r["text"][:ART_CHARS], r["basis"], r.get("alt_url") or r.get("url") or ""
    if txt:
        return txt[:ART_CHARS], "teaser", s.get("article_url") or ""
    return "", "headline", ""


def main():
    doc = load(DATA, None)
    if not doc:
        print("No data/signals.json"); return
    cache = load(CACHE, {})
    tries = cache.pop("_tries", {})
    excluded = cache.pop("_excluded", {})
    overrides = load(OVERRIDES, {})
    keep_ids = set(overrides.get("keep", []))
    for i in overrides.get("drop", []):
        excluded.setdefault(i, {"reason": "analyst override", "by": "analyst"})
    # 1. rules on every item
    gate = 0
    for s in doc["signals"]:
        if s["id"] in keep_ids:
            s["scope_status"] = "keep"; continue
        if s["id"] in excluded:
            continue
        v, why = rule_scope(s)
        if v == "drop":
            excluded[s["id"]] = {"title": s.get("title", "")[:140], "reason": why, "by": "rule"}; gate += 1
        elif s.get("scope_by") != "ai":
            s["scope_status"], s["scope_by"], s["scope_why"] = v, "rule", why
    removed = apply_exclusions(doc, excluded, keep_ids)
    sigs = doc["signals"]
    by_id = {s["id"]: s for s in sigs}
    for i, r in cache.items():
        if i in by_id:
            apply(by_id[i], r)
    print(f"Scope rules: {gate} newly excluded · {removed} removed from the feed · re-applied {sum(1 for i in cache if i in by_id)} cached AI results")

    def finish():
        apply_exclusions(doc, excluded, keep_ids)
        save(DATA, doc); save(CACHE, {**cache, "_tries": tries, "_excluded": excluded})

    def _watchdog():                       # last resort: whatever is stuck (slow site, hung socket), save what exists and end the run
        while time.time() < T0 + BUDGET + WATCHDOG_GRACE:
            time.sleep(1)
        print("WATCHDOG: time budget exceeded - saving the finished items and stopping", flush=True)
        try:
            finish()
        except Exception as e:
            print("watchdog save failed:", e)
        os._exit(0)
    threading.Thread(target=_watchdog, daemon=True).start()

    prov = provider()
    if "--apply-only" in sys.argv or not prov:
        if not prov and "--apply-only" not in sys.argv:
            print("No AI provider (set the ANTHROPIC_API_KEY secret, or run with GITHUB_TOKEN + 'models: read') - headlines are not rephrased "
                  "and 'unsure' items stay hidden.")
        finish(); return
    print(f"AI provider: {prov}" + (f" · model {ANTHROPIC_MODEL}" if prov == "anthropic" else f" · models {', '.join(GH_MODELS)}"))

    def wants_ai(s):
        c = cache.get(s["id"])
        if s["id"] in excluded or s["id"] in keep_ids and c:
            return False
        if not c:
            return True
        return c.get("basis") in ("headline-only", "teaser") and tries.get(s["id"], 0) < MAX_TRIES + 3 and s.get("source_basis") == "article"

    todo = [s for s in sigs if wants_ai(s)]
    todo.sort(key=lambda s: (s.get("scope_status") != "unsure", s.get("date", "")), reverse=False)   # unsure first (they are hidden)...
    todo.sort(key=lambda s: s.get("date", ""), reverse=True)                                          # ...but newest overall wins
    print(f"{len(todo)} items waiting for the AI step")
    calls = [0]; done = [0]

    def work(batch):
        if time.time() - T0 > BUDGET or calls[0] >= MAX_CALLS:
            return
        with ThreadPoolExecutor(max_workers=4) as ex:
            texts = list(ex.map(ensure_text, batch))
        items = []
        for s, (txt, basis, url) in zip(batch, texts):
            orig = s.get("title_pl") or s.get("title", "")
            it = {"id": s["id"], "original_headline": orig, "publisher": s.get("publisher", ""), "date": s.get("date", ""),
                  "basis": basis, "rule_verdict": s.get("scope_status") or ""}
            if txt:
                it["text"] = txt
            items.append((s, orig, txt, basis, url, it))
        payload = {"scope": SCOPE, "note": OVERRIDE_NOTE, "items": [x[5] for x in items]}
        try:
            model, got_items = call_ai(RULES, payload)
        except Stop:
            raise
        with LOCK:
            calls[0] += 1
            got = {x.get("id"): x for x in got_items if isinstance(x, dict)}
            for s, orig, txt, basis, url, _ in items:
                x = got.get(s["id"])
                if not x:
                    tries[s["id"]] = tries.get(s["id"], 0) + 1
                    continue
                if x.get("relevant") is False and s["id"] not in keep_ids:
                    excluded[s["id"]] = {"title": s.get("title", "")[:140], "by": "ai",
                                         "reason": str(x.get("reason") or "not Poland / not in scope")[:120]}
                    print(f"  OUT ({excluded[s['id']]['reason']}): {orig[:80]}")
                    continue
                if x.get("relevant") is not True and s.get("scope_status") != "keep":
                    continue                                         # no clear verdict on an unsure item: stay hidden
                src = f"{orig} {txt}"
                title_en = (x.get("title_en") or "").strip()
                head = (x.get("headline") or "").strip().rstrip(".")
                if not good_head(head, src):
                    head = title_en if (title_en and good_head(title_en, src) and title_en.lower() != orig.lower()) else ""
                if s.get("lang") != "pl" and head.lower() == orig.lower():
                    head = ""
                summ = re.sub(r"\s+", " ", x.get("summary") or "").strip() if txt else ""
                if summ and not good_sum(summ, src, basis):
                    print(f"  summary rejected (length/figures/language) for {s['id']}"); summ = ""
                if s.get("lang") == "pl" and not (title_en and not scope.looks_polish(title_en)):
                    title_en = ""
                r = {"headline": head, "title_en": title_en if s.get("lang") == "pl" else "", "summary": summ,
                     "scope": str(x.get("scope") or "")[:1], "src": url, "model": model, "basis": basis if summ else "headline-only",
                     "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                if not (head or summ or r["title_en"]):
                    tries[s["id"]] = tries.get(s["id"], 0) + 1
                    continue
                cache[s["id"]] = r; apply(s, r); done[0] += 1
            finish()
        time.sleep(PAUSE)

    batches = [todo[i:i + BATCH] for i in range(0, len(todo), BATCH)]
    try:
        with ThreadPoolExecutor(max_workers=THREADS) as ex:
            futs = [ex.submit(work, b) for b in batches]
            for f in futs:
                f.result()
    except Stop as e:
        print(f"STOP: {e}")
    finish()
    sg = doc["signals"]
    print(f"DONE - {done[0]} items rewritten with {calls[0]} AI requests · excluded in total: {len(excluded)} "
          f"(data/ai_rewrites.json -> _excluded; restore one by adding its id to data/scope_overrides.json -> keep)")
    print(f"Rephrased headline: {sum(1 for s in sg if s.get('display_title'))}/{len(sg)} · AI summary: {sum(1 for s in sg if s.get('summary_ai'))}/{len(sg)}")


if __name__ == "__main__":
    main()
