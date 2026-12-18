"""Poland Power Pulse - translate_backlog.py (18 Dec 2026)
One-off / on-demand job: translates EVERY remaining Polish headline and summary in data/signals.json to English.
Uses Azure AI Translator when AZURE_TRANSLATOR_KEY is set, otherwise the free Google endpoint (batched, with retries).
Polish originals are kept in title_pl / summary_pl. Headline-based summaries are rebuilt from the English headline.
Safe to re-run: already translated items are skipped; progress is saved every batch."""
import json, os, re, sys, time, urllib.request
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data" / "signals.json"
sys.path.insert(0, str(Path(__file__).resolve().parent))
from enrich_signals import headline_summary          # same wording as the dashboard's headline summaries

KEY, REGION = os.environ.get("AZURE_TRANSLATOR_KEY", ""), os.environ.get("AZURE_TRANSLATOR_REGION", "")
BUDGET = float(os.environ.get("PPP_TRANSLATE_MINUTES") or "40") * 60
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) PolandPowerPulse/12.3"}
T0 = time.time()
azure_ok = bool(KEY)


def azure(texts):
    global azure_ok
    try:
        req = urllib.request.Request(
            "https://api.cognitive.microsofttranslator.com/translate?api-version=3.0&from=pl&to=en",
            data=json.dumps([{"Text": t} for t in texts]).encode(),
            headers={"Ocp-Apim-Subscription-Key": KEY, "Ocp-Apim-Subscription-Region": REGION,
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return [x["translations"][0]["text"] for x in json.loads(r.read())]
    except Exception as e:
        print(f"  Azure failed ({str(e)[:70]}) - using the free translator"); azure_ok = False
        return None


def free(text):
    body = urlencode({"q": text}).encode()
    for attempt in range(5):
        try:
            req = urllib.request.Request("https://translate.googleapis.com/translate_a/single?client=gtx&sl=pl&tl=en&dt=t",
                                         data=body, headers={**UA, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0])
        except Exception as e:
            print(f"  free translator retry {attempt + 1}: {str(e)[:60]}")
            time.sleep(3 * (attempt + 1))
    return None


def translate(texts):
    """texts -> list of English texts (None where it failed). One request per ~3,500 characters."""
    texts = [re.sub(r"\s+", " ", t or "").strip() for t in texts]
    if azure_ok:
        res = azure(texts)
        if res:
            return res
    out = [None] * len(texts)
    i = 0
    while i < len(texts):
        grp, size = [], 0
        while i < len(texts) and (not grp or size + len(texts[i]) < 3500):
            grp.append(i); size += len(texts[i]) + 1; i += 1
        res = free("\n".join(texts[k] for k in grp))
        lines = res.split("\n") if res else []
        if len(lines) == len(grp):
            for k, r in zip(grp, lines):
                out[k] = r.strip()
        else:                                          # line count changed: translate one by one
            for k in grp:
                out[k] = free(texts[k])
        time.sleep(0.4)
    return out


def save(doc):
    tmp = DATA.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8"); tmp.replace(DATA)


def main():
    doc = json.loads(DATA.read_text(encoding="utf-8"))
    todo = [s for s in doc["signals"] if s.get("lang") == "pl" and not s.get("translated")]
    todo.sort(key=lambda s: s.get("date", ""), reverse=True)            # newest first
    print(f"Translator: {'Azure AI Translator' if KEY else 'free Google endpoint'} · {len(todo)} Polish items to translate")
    done = 0
    for b in range(0, len(todo), 40):
        if time.time() - T0 > BUDGET:
            print("Time budget reached - run again to finish"); break
        batch = todo[b:b + 40]
        texts, where = [], []
        for s in batch:
            pl_title = s.get("title_pl") or s.get("title", "")
            texts.append(pl_title); where.append((s, "title", pl_title))
            if s.get("summary") and s.get("summary_src") != "headline":
                pl_sum = s.get("summary_pl") or s["summary"]
                texts.append(pl_sum); where.append((s, "summary", pl_sum))
        res = translate(texts)
        ok_ids = set()
        for (s, field, pl), en in zip(where, res):
            if not en:
                continue
            if field == "title":
                s["title_pl"], s["title"] = pl, en; ok_ids.add(id(s))
            else:
                s["summary_pl"], s["summary"] = pl, en
        for s in batch:
            if id(s) in ok_ids:
                s["translated"] = True
                s.pop("tr_pending", None)
                if s.get("summary_src") == "headline" or not s.get("summary"):
                    s["summary"], s["summary_src"] = headline_summary(s), "headline"
                    s.setdefault("summary_method", "headline")
                done += 1
        save(doc)
        print(f"  {done}/{len(todo)} translated")
    left = sum(1 for s in doc["signals"] if s.get("lang") == "pl" and not s.get("translated"))
    print(f"DONE - translated {done} items this run · Polish items still untranslated: {left}")


if __name__ == "__main__":
    main()
