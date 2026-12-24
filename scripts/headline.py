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


def crisp(t):
    """Two-sentence headlines ('Billions for nuclear. Construction gaining momentum') keep the informative first sentence;
    quote marks, 'Watch:'-style labels and trailing source names go."""
    t = re.sub(r"[\"“”„]", "", t)
    parts = [x for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9ĄĆĘŁŃÓŚŹŻ])", t) if x.strip()]
    if len(parts) >= 2 and len(_words(t)) > 14 and len(_words(parts[0])) >= 5 and not re.search(r"\d\.$", parts[0]):
        t = parts[0]
    return t.rstrip(" .!")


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


VERB = re.compile(r"\b(signed|signs|received|receives|awarded|launch\w*|approv\w*|plans?|planned|will|has|have|had|start\w*|complet\w*|acquir\w*|won|win|open\w*|announc\w*|"
                  r"increas\w*|fell|rose|raise\w*|select\w*|appl\w*|issu\w*|agree\w*|build|builds|built|invest\w*|expect\w*|allocat\w*|grant\w*|publish\w*|propos\w*|"
                  r"adopt\w*|extend\w*|cancel\w*|delay\w*|postpon\w*|reach\w*|sell|sold|buy|bought|connect\w*|commission\w*|submit\w*|decid\w*|confirm\w*|name[sd]?|appoint\w*)\b", re.I)
NUM = re.compile(r"\b\d[\d.,]*\s?(%|pln|eur|mw|gw|mwh|gwh|bn|billion|million|mln|mld|kv|tpa|bcm|twh)|\b(pln|eur|usd)\s?\d", re.I)
CUT = re.compile(r"\s+(for further|for the|for a|to finance|to fund|in order to|as part of|aimed at|which|that|because|while|after|following|under|so that|according to|including)\b.*$", re.I)
FILLER = re.compile(r"^(another|also|in addition|moreover|meanwhile|however|according to .{0,40}?,)\s+", re.I)


def fact_headline(summary, title):
    """The sentence of the summary that carries an actor, an action and a figure, cut after the figure - e.g.
    'Polskie Elektrownie Jądrowe received PLN 8 billion in government bonds'."""
    best, best_sc = "", 0
    for k, sent in enumerate(SENT.split((summary or "").strip())[:6]):
        sent = re.sub(r"\([^)]{0,90}\)", "", sent).strip()
        n = len(_words(sent))
        if n < 6 or n > 60 or re.search(r"(czytaj|read more|subscribe|cookies|copyright|zaloguj|\b(reported|published|wrote|posted) on\b|it is known|latest (economic )?(news|information))", sent, re.I):
            continue
        sc = (2 if NUM.search(sent) else 0) + (2 if VERB.search(sent) else 0) + (1 if re.match(r"[A-ZŁŚŻĆ0-9]", sent) and not FILLER.match(sent) else 0) - 0.3 * k
        if sc > best_sc:
            best, best_sc = sent, sc
    if best_sc < 3:
        return ""
    h = best.rstrip(".!")
    m = NUM.search(h)
    if m and len(_words(h)) > 16:                       # cut the explanatory tail after the figure
        tail = CUT.search(h, m.end())
        if tail:
            h = h[:tail.start()]
    h = FILLER.sub("", h).strip(" ,;:-")
    if len(_words(h)) > 20:
        h = TAIL.sub("", h)
    if len(_words(h)) > 20:
        h = re.split(r"[,;:] ", h)[0]
    h = re.sub(r"\s+", " ", h)
    if (not VERB.search(h) or "|" in h or re.match(r"(in|on|at|from|due to|by|as of|since|during|it|they|this|these|those|he|she|also|prices|the project|the company|the plant|the auctions?|a |an |the (following|first|last) )\b|(january|february|march|april|may|june|july|august|september|october|november|december)\b|\d{1,2} (jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", h, re.I)
            or re.search(r"\b(the|of|a|an|in|to|with|for|and|or|by|at|on|from)$", h, re.I)):
        return ""
    a, b = _set(h), _set(title)
    if not (6 <= len(_words(h)) <= 20) or (a and b and len(a & b) / len(a | b) > 0.85):
        return ""
    return h[:1].upper() + h[1:]


def rephrase(title, summary=""):
    t = clean_title(title)
    if not t:
        return "", ""
    t = crisp(trim_long(sentence_case(t)))
    fh = fact_headline(summary, t)
    if fh:
        return fh, "rule-fact"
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
