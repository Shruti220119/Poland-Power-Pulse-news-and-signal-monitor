"""Poland Power Pulse - headline.py v1.0 (23 Dec 2026, stdlib only)

Rule-based headline for every item that the AI step has not rewritten yet, so that no news row shows the
publisher's headline untouched. It never invents anything: the new headline is the publisher's headline cleaned
up, or - when the headline is a teaser, a question or a label - the opening sentence of the article summary,
shortened at a natural break. The AI step (ai_rewrite.py) replaces it with a fully rewritten headline later.

    apply(item) -> True when display_title was set / changed
    rephrase(title_en, summary_en) -> (headline, method)
"""
import re

PENDING = re.compile(r"\s+\[English translation pending\]\s*$")
SUFFIX = re.compile(r"\s+[-–—|]\s+[^-–—|]{2,40}$")
LABEL = re.compile(r"^(\[[^\]]{2,20}\]|[A-ZĄĆĘŁŃÓŚŹŻ]{2,12}:|(wideo|video|zdjęcia|galeria|relacja|live|pilne|exclusive|analiza|opinia|komentarz|podcast)\s*[:|-])\s*", re.I)
WEAK_START = re.compile(r"^(how|why|what|who|when|where|is|are|can|will|does|do|should|czy|jak|dlaczego|co|kto|kiedy|gdzie|ile)\b", re.I)
SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"“‘'])")
TAIL = re.compile(r",\s+(the \w+ )?(said|says|told|added|noted)\b.*$|,?\s+(which|who|whose|where|while|although|as well as|according to|said|says|told|noted|added)\b.*$", re.I)
STOP = set("the a an of and for in on to at by with from as is are was were be been it its this that these those has have had will would "
           "into over under after before than also new".split())


def _words(t):
    return re.findall(r"[\w’'.-]+", t or "")


def _set(t):
    return {w for w in re.findall(r"[a-z0-9]{3,}", (t or "").lower()) if w not in STOP}


def clean_title(t):
    t = PENDING.sub("", t or "").strip()
    t = SUFFIX.sub("", t) if len(_words(t)) > 6 else t
    for _ in range(2):
        t = LABEL.sub("", t).strip()
    t = re.sub(r"\s+", " ", t).strip(" \"“”‘’'…")
    return t[:1].upper() + t[1:] if t else t


ACR = {"PSE", "PGE", "URE", "TGE", "PEJ", "SMR", "BESS", "LNG", "EU", "UK", "US", "USA", "ETS", "CCGT", "OCGT", "CHP", "TSO", "DSO", "OZE",
       "KSE", "NFOŚiGW", "ORLEN", "KGHM", "RES", "PV", "CO2", "GW", "MW", "GWH", "MWH", "NABE", "PLN", "EUR", "CEO", "AI", "FID", "CFD"}


def sentence_case(t):
    """ALL-CAPS headlines become readable; well-known acronyms keep their capitals."""
    if not t.isupper():
        return t
    out = []
    for i, w in enumerate(t.split()):
        core = re.sub(r"[^\wŚ]", "", w)
        out.append(w if core in ACR else (w.capitalize() if i == 0 else w.lower()))
    return " ".join(out)


def trim_long(t, limit=20):
    """A headline that runs on (RSS title carrying the whole lead) is cut at the first natural break."""
    if len(_words(t)) <= limit:
        return t
    for rx in (r"(?<=[.!?])\s+", r"\s+[-–—:]\s+", r",\s+", r"\s+(?=[A-Z][a-z]+ [a-z]+ (?:company|council|group|firm|operator)\b)"):
        part = re.split(rx, t)[0]
        if 6 <= len(_words(part)) <= limit:
            return part.rstrip(" ,;:-–—")
    return " ".join(t.split()[:limit]).rstrip(" ,;:-–—") + "…"


def weak(t):
    n = len(_words(t))
    return (n < 5 or n > 20 or t.endswith("?") or bool(WEAK_START.match(t)) or t.isupper()
            or bool(re.search(r"[:|]\s*$", t)) or t.count('"') >= 2 and n > 14)


def shorten(sentence, limit=18):
    """Opening sentence cut at a natural break so that it reads as a headline (no full stop)."""
    s = re.sub(r"\([^)]{0,80}\)", "", sentence or "")
    s = re.sub(r"\s+", " ", s).strip().rstrip(".!")
    s = TAIL.sub("", s) if len(_words(TAIL.sub("", s))) >= 6 else s
    if len(_words(s)) > limit:
        parts = re.split(r"[,;:] ", s)
        s = parts[0] if len(_words(parts[0])) >= 7 else s
    return s if 6 <= len(_words(s)) <= limit + 3 else ""


def lead(summary, title):
    for sent in SENT.split((summary or "").strip())[:2]:
        sent = sent.strip()
        n = len(_words(sent))
        if n < 6 or re.search(r"(czytaj|read more|subscribe|cookies|copyright|zaloguj|\b(reported|published|wrote|posted) on\b|latest (economic )?(news|information)|business in |all rights|^source:)", sent, re.I):
            continue
        a, b = _set(sent), _set(title)
        if a and b and len(a & b) / len(a | b) > 0.85:      # same sentence as the headline: no gain
            continue
        h = shorten(sent)
        if h:
            return h[:1].upper() + h[1:]
    return ""


def rephrase(title, summary=""):
    t = clean_title(title)
    if not t:
        return "", ""
    t = trim_long(sentence_case(t)).rstrip(".")
    cand = lead(summary, t)
    ov = len(_set(cand) & _set(t))
    if cand and ov >= 1 and (weak(t) or ov >= 3) and not re.search(r"\b(portal|slogan|edition|website|newsletter)\b", cand, re.I):
        return cand, "rule-lead"
    return t, "rule-clean"


def apply(s):
    """Sets s['display_title'] unless the AI step wrote one. Needs English text (translated items only)."""
    if s.get("display_method") == "ai" or s.get("summary_ai"):
        return False
    if (s.get("lang") == "pl" and not s.get("translated")) or s.get("tr_pending"):
        return False
    summ = s.get("summary") or ""
    head, how = rephrase(s.get("title") or "", summ)
    if not head or head == s.get("display_title"):
        return False
    s["display_title"], s["display_method"] = head, how
    return True
