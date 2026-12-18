"""Poland Power Pulse - ai_rewrite.py v1.1 (18 Dec 2026, stdlib only)
v1.1: STRICT RELEVANCE - an item stays only if it concerns POLAND and a concrete monitoring-scope development.
  Step 1 (rules, every item, no AI): removes generic/global energy wording, AI/tech trends, "X versus Y" pieces,
  CSR, sport, lifestyle, opinion, and articles whose text never mentions Poland or a Polish entity/place.
  Step 2 (AI): each remaining item is judged relevant / not relevant from the original article.
  Removed items are remembered (data/ai_rewrites.json -> _excluded) and removed again after every feed refresh.
For every item in data/signals.json it writes, FROM THE ORIGINAL ARTICLE:
  - display_title : a clear English headline focused on the monitoring-scope angle
                    (the dashboard already shows display_title first; the publisher headline is kept in
                    title / title_pl and is still shown under "Original source")
  - summary       : a 5-6 line (70-100 word) English summary written only from the article text
  - title         : English translation of Polish headlines (Polish kept in title_pl)
AI model: GitHub Models, called with the workflow's own GITHUB_TOKEN (permission `models: read`).
No Azure account, no API key and no secret are needed.
Results are cached in data/ai_rewrites.json, so each article is processed once and re-applied after every
feed refresh. Items whose article cannot be opened are retried on 3 runs; after that only the headline is
rephrased and the existing summary is kept (nothing is invented).
Usage: python scripts/ai_rewrite.py            (apply cache + process new items)
       python scripts/ai_rewrite.py --apply-only  (only re-apply the cache, no AI calls)"""
import json, os, re, sys, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from enrich_signals import get, resolve, article, gn_id, words, clean   # same article reader as the enrichment

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "signals.json"
CACHE = ROOT / "data" / "ai_rewrites.json"
TOKEN = os.environ.get("GITHUB_TOKEN", "")
ENDPOINT = os.environ.get("PPP_AI_ENDPOINT") or "https://models.github.ai/inference/chat/completions"
MODELS = [m.strip() for m in (os.environ.get("PPP_AI_MODELS") or
          "openai/gpt-4.1-mini,openai/gpt-4o-mini,openai/gpt-4.1-nano").split(",") if m.strip()]
BUDGET = float(os.environ.get("PPP_AI_MINUTES") or "25") * 60
MAX_CALLS = int(os.environ.get("PPP_AI_MAX_CALLS") or "140")
BATCH = int(os.environ.get("PPP_AI_BATCH") or "6")          # items per AI request
PAUSE = float(os.environ.get("PPP_AI_PAUSE") or "4.5")      # seconds between requests (free tier: ~15 per minute)
ART_CHARS = 1800                                            # article text sent per item
MAX_TRIES = 3
T0 = time.time()

SCOPE = """MONITORING SCOPE (Poland power sector):
A Policy & market design (energy law, RES/offshore acts, capacity market, CfDs, tariffs, price caps, ETS/CBAM, NECP)
B Thermal generation & nuclear (coal/lignite units, CCGT/OCGT, CHP, phase-outs, nuclear & SMR programmes)
C Storage & renewables (offshore/onshore wind, solar PV, BESS, pumped hydro, biomethane, hydrogen projects)
D Company & transaction signals (strategy, results, investments, M&A, financing, contracts awarded, leadership)
E Infrastructure & system development (transmission/distribution grids, grid connections, interconnectors, district heating)
F Demand & flexibility (data centres, electrification, EVs/charging, DSR, prosumers, smart meters)
G Competitiveness & just transition (coal mining, energy-intensive industry, energy poverty, coal regions)
H Market data & system operations (power prices, records, outages, balancing, security of supply, cyber)
I Adjacent sectors affecting power (gas/LNG, heat pumps, industry decarbonisation, green finance)"""

RULES = """You are an energy-market analyst editing a Poland power-sector news monitor.
For EACH item first decide "relevant" (true/false). TRUE only if BOTH:
  (a) it concerns POLAND - Polish power/gas/heat market, Polish companies, assets, regulators, government policy,
      or a foreign/EU development whose impact on Poland is explicitly stated in the text; and
  (b) it reports a concrete development inside the monitoring scope below.
  FALSE for: general or global commentary (e.g. "AI versus green energy"), technology trends, opinion, interviews,
  lifestyle, CSR/sponsorship, sport, culture, consumer advice, job ads, non-power industries, and news about other
  countries with no stated Polish impact. Give "reason" (max 12 words) and "scope" (letter A-I, or "" if false).
Then for relevant items return:
- "headline": English, 8-14 words, factual, specific. Lead with the actor (company/institution), then the concrete
  action, then the asset/project and key figure (MW, PLN/EUR, date) when stated. Frame it around the most relevant
  monitoring-scope angle. No clickbait, questions, quotes, opinions, or words like High/Medium/Low.
- "title_en": a faithful English translation of the original headline (copy it if already English).
- "summary": English, 4-5 sentences, 70-100 words, written ONLY from the ARTICLE TEXT: what happened, who is
  involved, key numbers/dates, and the stated next step or context. Neutral tone. Do not add facts, figures,
  forecasts or implications that are not in the text. If the text is thin, write fewer sentences rather than guess.
Return JSON only: {"items":[{"id":"...","relevant":true,"scope":"C","reason":"...","headline":"...","title_en":"...","summary":"..."}]}"""

HEAD_ONLY = """You are an energy-market analyst editing a Poland power-sector news monitor. The article text is NOT
available. For EACH item first decide "relevant" (true only if the headline clearly concerns POLAND and a concrete
development inside the monitoring scope; false for generic/global commentary, technology trends, opinion, lifestyle,
CSR, sport, consumer advice, non-power topics) with "reason" (max 12 words). For relevant items return "headline" (English, 8-14 words, factual, actor + action + asset, framed on the
monitoring-scope angle, using ONLY facts in the original headline) and "title_en" (faithful English translation).
Return JSON only: {"items":[{"id":"...","relevant":true,"reason":"...","headline":"...","title_en":"..."}]}"""



# ── STRICT SCOPE + POLAND GATE (v1.1) ──────────────────────────────────────
# An item stays in the dashboard only if (1) it is about POLAND and (2) it reports a concrete development
# inside the monitoring scope. Generic words such as "energy", "green energy", "energetyka" do NOT count.
POLAND = re.compile(
    r"\bpoland\b|\bpolish\b|\bpols(ka|ki|kie|kiej|kim|kich|ce|ka)\b|\bpolsk\w*|\bw polsce\b|warsaw|warszaw|\bkse\b|"
    r"\b(pge|tauron|enea|energa|orlen|pgnig|pse|ure|tge|gaz-system|ze pak|zepak|polenergia|pej|pgg|bogdanka|jsw|"
    r"węglokoks|weglokoks|nabe|nfoś\w*|nfos\w*|bgk|pfr|kghm|azoty|synthos|osge|pck|columbus|respect energy)\b|"
    r"bałtyk|baltyk|baltica|baltic power|baltic pipe|bełchat|belchat|turów|turow|kozienic|opol[eu]|jaworzn|ostrołęk|"
    r"ostrolek|połaniec|polaniec|rybnik|dolna odra|lubiatow|kopalino|choczew|żarnowc|zarnowc|włocławek|stalowa wola|"
    r"świnouj|swinouj|gdańsk|gdansk|gdyni|szczecin|kraków|krakow|katowic|wrocław|wroclaw|poznań|poznan|łódź|lodz|"
    r"lublin|białystok|rzeszów|śląsk|slask|silesia|pomorz|pomerania|mazow|wielkopol|małopol|podkarpac|"
    r"\bsejm\w*|\bsenat\w*|\brząd\w*|\brzad\w*|ministerstw\w*|minister\w* (klimatu|energii|aktywów)|"
    r"\btusk\b|nawrock|hennig-kloska|motyka|domański|prezes ure|dziennik ustaw|"
    r"\bzł\b|\bpln\b|\bmld zł|\bmln zł", re.I)

SCOPE_TERMS = re.compile(
    r"electricity|power (plant|station|market|grid|price|generation|purchase|demand|supply|system|unit|project|sector)|"
    r"\bgrid\b|wind (farm|power|turbine|project|auction)|offshore wind|onshore wind|solar (farm|park|pv|plant)|\bpv\b|"
    r"photovolt|battery (storage|project)|energy storage|\bbess\b|pumped|hydropower|nuclear|\bsmr\b|reactor|"
    r"ccgt|ocgt|gas[- ]fired|gas turbine|coal (plant|unit|phase|mine|mining|exit|power)|lignite|\bchp\b|cogenerat|"
    r"district heating|heat pump|hydrogen|electroly|biomethane|biogas|biomass|capacity (market|auction)|\bcfd\b|"
    r"contract for difference|renewable|\bppa\b|tariff|price (cap|freeze)|interconnect|transmission|distribution grid|"
    r"substation|repower|curtail|blackout|redispatch|balancing|\bets\b|emission allowance|\bco2 price|cbam|necp|"
    r"pep ?2040|\blng\b|\bfsru\b|gas (market|price|supply|import|pipeline|storage)|data cent(er|re)|smart meter|"
    r"prosumer|net-billing|demand response|\bdsr\b|ev charging|charging (station|point)|energy (law|act|regulat|"
    r"security|price|bill|tariff|transition|cluster|communit|poverty|mix|auction|market|storage|company|group)|"
    r"utilit(y|ies)|just transition|"
    r"prąd\w*|energi[aię] elektryczn|energii elektrycznej|elektrown\w*|elektrociepł\w*|ciepłown\w*|cieplown\w*|"
    r"farm\w* wiatrow\w*|wiatrak\w*|energetyk\w* wiatrow|morsk\w* farm|offshore|lądow\w* farm|fotowolt\w*|"
    r"magazyn\w* energii|magazyn\w* ciepła|jądrow\w*|atomow\w*|\bsmr\b|reaktor\w*|\bwęgl\w*|\bwegl\w*|"
    r"kopal(ni|ń)\w* węgl|górnictw\w*|gornictw\w*|kogenera\w*|blok\w* (gazow|węglow|energetyczn)|gazow\w*|"
    r"wodór|wodor\w*|biometan\w*|biogaz\w*|biomas\w*|sieci? (elektro|energ|przesył|dystryb|ciepł|gaz)\w*|"
    r"przesył\w*|dystrybuc\w*|operator\w* system\w*|rynek mocy|rynku mocy|aukcj\w* (oze|mocy|offshore)|"
    r"kontrakt\w* różnicow\w*|taryf\w*|\boze\b|odnawialn\w* źród|cen\w* (energii|prądu|gazu|ciepła)|"
    r"centr\w* danych|licznik\w* (zdaln|inteligent)|prosument\w*|net-billing|klaster\w* energ|spółdziel\w* energ|"
    r"bilansow\w*|ubóstw\w* energ|uprawnie\w* do emisji|transformacj\w* energetyczn|bezpieczeństw\w* energetyczn|"
    r"pomp\w* ciepła|ciepłownict\w*|ogrzewan\w* systemow|przyłącz\w*|"
    r"\b(pge|tauron|enea|energa|pgnig|pse|ure|tge|gaz-system|ze pak|zepak|polenergia|pej|pgg|bogdanka|"
    r"węglokoks|weglokoks|nabe|baltic power|bałtyk|baltyk|baltica|osge|orlen|synthos green|bwrx\S*|small modular)\b", re.I)

NOT_SCOPE = re.compile(
    r"sztuczn\w* inteligencj|artificial intelligence|\bai\b(?! data cent)|chatgpt|"
    r"sponsor|\bklub\w*|drużyn|mecz\w*|\bliga\b|esport|siatk|piłk|koszyk|hokej|żużel|kibic|\bsport|football|"
    r"turyst|tourism|wakac|kultur|koncert|teatr|muzeum|museum|wystaw|exhibition|\bfilm|serial|"
    r"uczni|szkoł|school|dzieci|children|młodzież|charit|wolontar|darowizn|konkurs|plebiscyt|piknik|festiwal|"
    r"jak wybrać|poradnik|krok po kroku|czy warto|ile kosztuje|how to choose|"
    r"opinion|op-ed|felieton|komentarz|wywiad|interview|podcast|webinar|szkoleni|"
    r"kryptowalut|crypto|nieruchomoś|real estate|kopalni\w* soli|salt mine|wielick|bochni|"
    r"oferta pracy|\bjob\b|horoskop|pogoda na|samolot|aircraft|airbus|toyota|autobus|tramwaj|pociąg|"
    r"\bkontra\b|\bversus\b|\bvs\.?\b|na świecie|world'?s (largest|fastest|first)|w europie i na świecie", re.I)

OVERRIDES = ROOT / "data" / "scope_overrides.json"     # optional analyst list: {"keep": [ids], "drop": [ids]}


def scope_check(s):
    """True = keep · False = remove · None = undecided (the AI decides)."""
    head = f"{s.get('title', '')} {s.get('title_pl', '')} {s.get('display_title', '')}"
    body = "" if s.get("summary_src") == "headline" else f"{s.get('summary', '')} {s.get('summary_pl', '')}"
    text = f"{head} {body} {s.get('source_text', '')}"
    if NOT_SCOPE.search(head):
        return False, "off-scope topic in headline"
    if not SCOPE_TERMS.search(head) and not SCOPE_TERMS.search(body):
        return False, "no monitoring-scope topic (generic energy wording only)"
    if POLAND.search(text):
        return True, ""
    if s.get("source_text") or s.get("summary_method") == "article":
        return False, "article does not concern Poland"
    return None, "Poland link not visible in the headline - AI checks the article"


def apply_exclusions(doc, excluded, overrides):
    keep_ids = set(overrides.get("keep", []))
    for i in overrides.get("drop", []):
        excluded.setdefault(i, {"reason": "analyst override"})
    before = len(doc["signals"])
    doc["signals"] = [s for s in doc["signals"] if s["id"] in keep_ids or s["id"] not in excluded]
    return before - len(doc["signals"])


# ── cache ──────────────────────────────────────────────────────────────────
def load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save(path, obj):
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(path)


def apply(s, r):
    """Write one cached result into the dashboard item (safe to repeat after every feed refresh)."""
    if r.get("headline"):
        s["display_title"] = r["headline"]
    if s.get("lang") == "pl" and r.get("title_en"):
        s["title_pl"] = s.get("title_pl") or s.get("title", "")
        s["title"] = r["title_en"]
        s["translated"] = True
        s.pop("tr_pending", None)
    if r.get("summary"):
        if (s.get("lang") == "pl" and s.get("summary_src") != "headline" and s.get("summary")
                and not s.get("summary_pl") and not s.get("summary_ai") and s["summary"] != r["summary"]):
            s["summary_pl"] = s["summary"]
        s["summary"] = r["summary"]
        s["summary_method"] = "article"                 # feed_fetcher keeps article summaries on refresh
        s["summary_src"] = r.get("src") or s.get("summary_src") or ""
        s["summary_ai"] = r.get("model", "ai")
        s.pop("sum_tries", None)


# ── article text ───────────────────────────────────────────────────────────
def article_text(s):
    """(text, url). Uses the text already read by enrich_signals.py, otherwise opens the original article."""
    txt = clean(s.get("source_text") or "")
    url = s.get("article_url") or ""
    if words(txt) >= 60:
        return txt[:ART_CHARS], url
    link0 = (s.get("links") or [{}])[0].get("url", "")
    url = url or resolve(link0)
    if not url or gn_id(url):
        return "", ""
    try:
        final, page = get(url)
        lead, desc = article(page)
    except Exception as e:
        print(f"  SKIP {url[:80]}: {str(e)[:60]}")
        return "", url
    text = clean(f"{desc} {lead}") if desc and desc[:60] not in lead else clean(lead or desc)
    if words(text) >= 40:
        s["source_text"] = s.get("source_text") or lead[:2500]
        if final and not gn_id(final):
            s["article_url"] = final
            if s.get("links"):
                s["links"][0]["url"] = final
    return text[:ART_CHARS], final


# ── GitHub Models ──────────────────────────────────────────────────────────
class Stop(Exception):
    pass


def call_ai(system, payload):
    """One chat request; walks down the model list when a model's daily quota is used up."""
    while MODELS:
        model = MODELS[0]
        body = {"model": model, "temperature": 0.2, "max_tokens": 2500,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system},
                             {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}]}
        req = urllib.request.Request(ENDPOINT, data=json.dumps(body).encode(), headers={
            "Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json",
            "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                out = json.loads(r.read().decode("utf-8", "replace"))
            txt = out["choices"][0]["message"]["content"]
            txt = re.sub(r"^```(?:json)?|```$", "", txt.strip()).strip()
            return model, json.loads(txt).get("items", [])
        except urllib.error.HTTPError as e:
            info = e.read().decode("utf-8", "replace")[:200]
            if e.code in (401, 403) and "rate" not in info.lower():
                raise Stop(f"GitHub Models refused access ({e.code}). Check the workflow has 'permissions: models: read'. {info}")
            if e.code == 429:
                wait = int(e.headers.get("retry-after") or "60")
                kind = e.headers.get("x-ratelimit-type") or ""
                if "Day" in kind or wait > 120:
                    print(f"  {model}: daily limit reached - switching model"); MODELS.pop(0); continue
                print(f"  {model}: busy, waiting {wait}s"); time.sleep(min(wait, 90)); continue
            if e.code in (400, 404, 422):
                print(f"  {model}: not usable ({e.code} {info[:90]}) - switching model"); MODELS.pop(0); continue
            print(f"  {model}: HTTP {e.code} - retry in 20s"); time.sleep(20); continue
        except (json.JSONDecodeError, KeyError) as e:
            print(f"  {model}: unreadable answer ({str(e)[:50]}) - batch skipped"); return model, []
        except Exception as e:
            print(f"  {model}: network error {str(e)[:60]} - retry in 15s"); time.sleep(15); continue
    raise Stop("All GitHub Models in PPP_AI_MODELS reached their daily limit - the rest continues on the next run.")


# ── checks: never accept invented numbers or malformed text ──────────────────
NUMS = re.compile(r"\d+(?:[.,]\d+)?")


def nums(t):
    return {n.replace(",", ".").rstrip("0").rstrip(".") for n in NUMS.findall(t or "")}


def good_head(h, src):
    return h and 4 <= words(h) <= 20 and nums(h) <= nums(src) and not re.search(r"\b(high|medium|low)\b\s*$", h, re.I)


def good_sum(t, src):
    return t and 35 <= words(t) <= 140 and len(nums(t) - nums(src)) <= 1


# ── main ───────────────────────────────────────────────────────────────────
def main():
    doc = load(DATA, None)
    if not doc:
        print("No data/signals.json"); return
    sigs = doc.get("signals", [])
    cache = load(CACHE, {})
    tries = cache.pop("_tries", {})
    excluded = cache.pop("_excluded", {})
    overrides = load(OVERRIDES, {})
    keep_ids = set(overrides.get("keep", []))
    gate_out = 0
    for s in sigs:                                            # v1.1: strict scope + Poland gate, no AI needed
        if s["id"] in keep_ids or s["id"] in excluded:
            continue
        ok, why = scope_check(s)
        if ok is False:
            excluded[s["id"]] = {"title": s.get("title", "")[:140], "reason": why, "by": "rule"}
            gate_out += 1
    removed = apply_exclusions(doc, excluded, overrides)
    sigs = doc["signals"]
    print(f"Scope gate: {gate_out} newly excluded by rules · {removed} irrelevant items removed from the feed")
    by_id = {s["id"]: s for s in sigs}
    for i, r in cache.items():
        if i in by_id:
            apply(by_id[i], r)
    print(f"Re-applied {sum(1 for i in cache if i in by_id)} cached AI headlines/summaries")
    if "--apply-only" in sys.argv or not TOKEN:
        if not TOKEN and "--apply-only" not in sys.argv:
            print("GITHUB_TOKEN missing - rules applied, AI step skipped")
        save(DATA, doc); save(CACHE, {**cache, "_tries": tries, "_excluded": excluded}); return

    todo = [s for s in sigs if s["id"] not in excluded and s["id"] not in cache or (cache[s["id"]].get("basis") == "headline-only"
                                                          and tries.get(s["id"], 0) < MAX_TRIES + 3)]
    todo.sort(key=lambda s: s.get("date", ""), reverse=True)              # newest first
    print(f"AI models: {', '.join(MODELS)} · {len(todo)} items waiting")
    calls = done = 0
    try:
        for b in range(0, len(todo), BATCH * 4):
            if time.time() - T0 > BUDGET or calls >= MAX_CALLS:
                break
            wave = todo[b:b + BATCH * 4]
            with ThreadPoolExecutor(max_workers=8) as ex:                 # open 8 articles at a time
                texts = list(ex.map(article_text, wave))
            full, thin = [], []
            for s, (txt, url) in zip(wave, texts):
                orig = s.get("title_pl") or s.get("title", "")
                if words(txt) >= 40:
                    full.append((s, orig, txt, url))
                else:
                    tries[s["id"]] = tries.get(s["id"], 0) + 1
                    undecided = scope_check(s)[0] is None          # Poland link unclear: AI judges the headline now
                    if (tries[s["id"]] >= MAX_TRIES or undecided) and s["id"] not in cache:
                        thin.append((s, orig, "", url))
            for group, system in ((full, RULES), (thin, HEAD_ONLY)):
                for g in range(0, len(group), BATCH):
                    if time.time() - T0 > BUDGET or calls >= MAX_CALLS:
                        break
                    part = group[g:g + BATCH]
                    payload = {"scope": SCOPE, "items": [
                        {"id": s["id"], "original_headline": o, "publisher": s.get("publisher", ""),
                         "date": s.get("date", ""), **({"article_text": t} if t else {})} for s, o, t, _ in part]}
                    model, items = call_ai(system, payload); calls += 1
                    got = {x.get("id"): x for x in items if isinstance(x, dict)}
                    for s, o, t, url in part:
                        x = got.get(s["id"]) or {}
                        if x.get("relevant") is False and s["id"] not in keep_ids:
                            excluded[s["id"]] = {"title": s.get("title", "")[:140], "by": "ai",
                                                 "reason": str(x.get("reason") or "not Poland / not in scope")[:120]}
                            print(f"  OUT ({excluded[s['id']]['reason']}): {s.get('title', '')[:80]}")
                            continue
                        src = f"{o} {t}"
                        title_en = (x.get("title_en") or "").strip()
                        head = (x.get("headline") or "").strip().rstrip(".")
                        if not good_head(head, src):
                            head = title_en if good_head(title_en, src) else ""
                        summ = re.sub(r"\s+", " ", x.get("summary") or "").strip() if t else ""
                        if summ and not good_sum(summ, src):
                            print(f"  summary rejected (length/figures) for {s['id']}"); summ = ""
                        if not (head or summ):
                            continue
                        r = {"headline": head, "title_en": title_en if s.get("lang") == "pl" else "",
                             "summary": summ, "src": url, "model": model,
                             "basis": "article" if summ else "headline-only",
                             "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
                        cache[s["id"]] = r; apply(s, r); done += 1
                    apply_exclusions(doc, excluded, overrides)
                    save(DATA, doc); save(CACHE, {**cache, "_tries": tries, "_excluded": excluded})
                    time.sleep(PAUSE)
    except Stop as e:
        print(f"STOP: {e}")
    apply_exclusions(doc, excluded, overrides); sigs = doc["signals"]
    save(DATA, doc); save(CACHE, {**cache, "_tries": tries, "_excluded": excluded})
    print(f"Excluded as not Poland / not in scope: {len(excluded)} items in total "
          f"(listed in data/ai_rewrites.json under _excluded; restore one by adding its id to "
          f"data/scope_overrides.json -> keep)")
    art = sum(1 for s in sigs if s.get("summary_ai"))
    print(f"DONE - {done} items rewritten this run with {calls} AI requests")
    print(f"Items with AI headline: {sum(1 for s in sigs if s.get('display_title'))}/{len(sigs)} · "
          f"AI summary from the original article: {art}/{len(sigs)}")


if __name__ == "__main__":
    main()
