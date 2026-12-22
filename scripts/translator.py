"""Poland Power Pulse - translator.py v1.0 (18 Dec 2026, stdlib only)

Polish -> English translation that cannot silently fail.

Why the old version left ~90 % of Polish items untranslated: it used ONE free endpoint, any error (HTTP 429,
blocked runner address, changed answer format) made the whole batch return nothing, and the item was simply
left in Polish. Now:
  1. Providers are tried in turn, and a provider that fails is skipped for the rest of the run:
        Azure AI Translator (AZURE_TRANSLATOR_KEY / _REGION)  ->  Google web endpoint (no key)
        ->  MyMemory (no key)  ->  Lingva mirror (no key)
  2. Every answer is CHECKED: empty, unchanged, or still-Polish output is rejected and the next provider is
     tried for that text. A text is only returned when it really reads as English.
  3. translate() returns None for a text it could not translate - callers keep the item "untranslated" so it
     is retried next run (and the dashboard never shows Polish text as if it were English).
"""
import json, os, re, time, urllib.request, urllib.error
from urllib.parse import quote, urlencode

try:
    from scope import looks_polish
except Exception:                                  # pragma: no cover
    from scripts.scope import looks_polish

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36 PolandPowerPulse/13"}
KEY = os.environ.get("AZURE_TRANSLATOR_KEY", "")
REGION = os.environ.get("AZURE_TRANSLATOR_REGION", "")
ORDER = [p.strip() for p in (os.environ.get("PPP_TRANSLATORS") or "azure,google,mymemory,lingva").split(",") if p.strip()]
_DEAD = set()                                      # providers that failed hard in this run
DEADLINE = [None]                                  # absolute time after which NO translation call is made (set by the caller)


def set_deadline(ts):
    DEADLINE[0] = ts


def _late():
    return DEADLINE[0] is not None and time.time() > DEADLINE[0]
_STATS = {}


def _http(url, data=None, headers=None, timeout=25):
    req = urllib.request.Request(url, data=data, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


def _retry(fn, tries=2):
    """One retry with a short pause. A throttled provider (HTTP 429) is NOT waited for: the next provider is tried at once."""
    for i in range(tries):
        if _late():
            raise TimeoutError("translation time budget used up")
        try:
            return fn()
        except urllib.error.HTTPError as e:
            if e.code in (400, 401, 403, 404, 429) or i == tries - 1:
                raise
            time.sleep(2)
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2)


# ── providers: each takes ONE text and returns the English text (or raises) ──
def _azure(text):
    if not KEY:
        raise RuntimeError("no Azure key")
    body = json.dumps([{"Text": text}]).encode()
    out = _retry(lambda: _http("https://api.cognitive.microsofttranslator.com/translate?api-version=3.0&from=pl&to=en", body,
                               {"Ocp-Apim-Subscription-Key": KEY, "Ocp-Apim-Subscription-Region": REGION,
                                "Content-Type": "application/json"}))
    return json.loads(out)[0]["translations"][0]["text"]


def _google(text):
    body = urlencode({"q": text}).encode()
    out = _retry(lambda: _http("https://translate.googleapis.com/translate_a/single?client=gtx&sl=pl&tl=en&dt=t", body,
                               {"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"}))
    data = json.loads(out)
    return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0])


def _mymemory(text):
    if len(text) > 480:                            # free tier limit per request
        raise ValueError("too long for MyMemory")
    out = _retry(lambda: _http("https://api.mymemory.translated.net/get?" + urlencode({"q": text, "langpair": "pl|en"})))
    data = json.loads(out)
    if int(data.get("responseStatus", 0)) != 200:
        raise RuntimeError(str(data.get("responseDetails"))[:80])
    return data["responseData"]["translatedText"]


def _lingva(text):
    if len(text) > 900:
        raise ValueError("too long for Lingva")
    out = _retry(lambda: _http("https://lingva.ml/api/v1/pl/en/" + quote(text, safe="")))
    return json.loads(out)["translation"]


PROVIDERS = {"azure": _azure, "google": _google, "mymemory": _mymemory, "lingva": _lingva}


def usable_providers():
    return [p for p in ORDER if p in PROVIDERS and p not in _DEAD and (p != "azure" or KEY)]


def name():
    u = usable_providers()
    return " -> ".join(u) if u else ""


def stats():
    return dict(_STATS)


# ── quality check ────────────────────────────────────────────────────────────
def good(src, out):
    """Accept only text that really is English: non-empty, changed, not Polish, similar length."""
    o = (out or "").strip()
    s = (src or "").strip()
    if not o or "<html" in o.lower() or "error 4" in o.lower()[:40]:
        return False
    if o.lower() == s.lower() and len(s.split()) > 2:
        return False
    if looks_polish(o):
        return False
    if len(o) < 0.3 * len(s) or len(o) > 3.5 * len(s) + 20:
        return False
    return True


def _chunks(text, size=1400):
    parts, cur = [], ""
    for sent in re.split(r"(?<=[.!?])\s+", text.strip()) or [text]:
        while len(sent) > size:                    # one huge sentence: hard split
            if cur:
                parts.append(cur); cur = ""
            parts.append(sent[:size]); sent = sent[size:]
        if cur and len(cur) + len(sent) + 1 > size:
            parts.append(cur); cur = sent
        else:
            cur = (cur + " " + sent).strip()
    if cur:
        parts.append(cur)
    return parts


def _one(text):
    """Translate one text; providers are tried in order and every answer is verified."""
    last = None
    for p in usable_providers():
        if _late():
            return None
        try:
            out = " ".join(PROVIDERS[p](c) for c in _chunks(text)).strip() if len(text) > 1400 else PROVIDERS[p](text).strip()
        except ValueError:
            continue                                # provider cannot take this length - try the next, stays alive
        except Exception as e:
            last = f"{p}: {str(e)[:60]}"
            _STATS[p + "_errors"] = _STATS.get(p + "_errors", 0) + 1
            _STATS[p + "_streak"] = _STATS.get(p + "_streak", 0) + 1
            if _STATS[p + "_streak"] >= 3:                 # 3 failures in a row: stop using it for this run
                _DEAD.add(p); print(f"  TRANSLATE: {p} switched off for this run ({last})")
            continue
        _STATS[p + "_streak"] = 0
        if good(text, out):
            _STATS[p + "_ok"] = _STATS.get(p + "_ok", 0) + 1
            return out
        _STATS[p + "_rejected"] = _STATS.get(p + "_rejected", 0) + 1
    return None


def _batch_google(texts):
    """Many short headlines in ONE Google request (joined by newlines); falls back to one-by-one on a count mismatch."""
    if "google" in _DEAD or "google" not in ORDER or _late():
        return None
    try:
        res = _google("\n".join(re.sub(r"\s+", " ", t).strip() for t in texts)).split("\n")
    except Exception:
        return None
    return [r.strip() for r in res] if len(res) == len(texts) else None


def translate(texts, batch=True):
    """texts -> list of English strings (None for a text that could not be translated reliably).
       Empty / "-" texts come back as "". Returns None only when no provider is available at all."""
    if not usable_providers():
        return None
    out = [None] * len(texts)
    idx = []
    for i, t in enumerate(texts):
        if not (t or "").strip() or t.strip() == "-":
            out[i] = ""
        else:
            idx.append(i)
    # fast path: short texts in groups of up to ~3,000 characters through one Google call
    if batch and not KEY:
        short = [i for i in idx if len(texts[i]) < 400]
        k = 0
        while k < len(short):
            grp, size = [], 0
            while k < len(short) and (not grp or size + len(texts[short[k]]) < 3000):
                grp.append(short[k]); size += len(texts[short[k]]) + 1; k += 1
            res = _batch_google([texts[i] for i in grp])
            if res:
                for i, r in zip(grp, res):
                    if good(texts[i], r):
                        out[i] = r; _STATS["google_ok"] = _STATS.get("google_ok", 0) + 1
            time.sleep(0.3)
    for i in idx:
        if _late() or not usable_providers():
            break
        if out[i] is None:
            out[i] = _one(texts[i])
    return out
