"""Poland Power Pulse feed fetcher
v13.4 (23 Dec 2026): ALL YEARS FROM 2020 AGAIN + STRONGER DUPLICATE CHECK
  - History search and dashboard cover every year 2020 -> today (HISTORY_YEARS / SKIP_YEARS default to all / none).
  - Duplicates: identical headlines (Polish or English) and the same story in Polish and English are merged.
v13.3 (23 Dec 2026): NO ITEM CAP BY DEFAULT - every in-scope item is kept (PPP_MAX_ITEMS / PPP_MAX_PER_YEAR = 0).
  A limit can still be set with those GitHub variables if signals.json becomes too large.
v13.2 (23 Dec 2026): HISTORY FOR 2020 AND 2021 ONLY + DASHBOARD YEARS 2020, 2021, 2024, 2025, 2026
  - History search collects ONLY the years in HISTORY_YEARS (default 2020, 2021; GitHub variable
    PPP_HISTORY_YEARS can change it). 2022 and 2023 are not searched. The history restarts once
    automatically (new signature) so months lost earlier are collected again.
  - Items dated in SKIP_YEARS (default 2022, 2023; variable PPP_SKIP_YEARS) are not added and are
    removed from signals.json, so the dashboard shows 2020, 2021, 2024, 2025 and 2026.
  - The old "newest 6,000 items" cut removed 2020-2021 every time. Items are now kept per year
    (MAX_PER_YEAR, default 2,500) with an overall cap of MAX_ITEMS (default 14,000), so every kept year survives.
  - Waiting Polish items are translated one year at a time in turn (not newest first), so 2020-2021 items
    are translated in the same runs as current news.
  - Step limit lowered to 23 minutes (the workflow allows 25) so signals.json is always written.
  - Repaired copy-paste damage: NEWS_PAGES lists and the A_TAG, find_feed and URL_DATE regular expressions.
v13.0 (18 Dec 2026): ONE SCOPE DEFINITION + VERIFIED TRANSLATION + NO FILLER SUMMARIES
  - Scope: scripts/scope.py is the single test (Poland AND a concrete power-sector topic). It is applied to every new
    item and to EVERY stored item on every run, and items the AI step judged irrelevant (data/ai_rewrites.json ->
    _excluded) are never re-added. Items the rules cannot decide are kept as scope_status = "unsure" and stay hidden
    in the dashboard until the AI step confirms them.
  - Translation: scripts/translator.py (Azure -> Google -> MyMemory -> Lingva); an item is marked translated only when
    the result is verified English. Polish text is never left in the English fields.
  - Summaries: enrich_signals.py v3 / ai_rewrite.py v2 own them; the fetcher only carries their results over.
v12.3 (18 Dec 2026): STRICT MONITORING SCOPE + FAST TRANSLATION
v12.2 (18 Dec 2026): TRANSLATION THAT ALWAYS RUNS + SUMMARIES KEPT
v12.1 (18 Dec 2026): REPAIRED COPY
v12.0 (18 Dec 2026): HISTORY FROM 2020 THAT ACTUALLY RUNS + EXPANDED-SCOPE SEARCHES
v11.2 (17 Dec 2026): items PARTLY about Poland are kept.
v11.1 (17 Dec 2026): POLAND-ONLY GUARD
v11.0 (17 Dec 2026): EXPANDED MONITORING SCOPE + NEWS FROM 1 JAN 2020
v10.3: whole run capped so it always finishes inside the 30-minute cycle.
v10.2: signals.json records "fetcher" so you can see in the repo which script last wrote it.
v10: the additional sources in config/additional_feed_sources.json are checked on every run.

Every run (the GitHub workflow runs it every 30 minutes) EVERY website in the source registry is read
DIRECTLY from the website itself:
  A. Direct RSS feeds - the known publisher feeds.
  B. Direct website reading - the site's own RSS/Atom feed, otherwise its news / press / current-report page.
  C. Google News "site:" searches - safety net only. Set USE_GOOGLE_NEWS = False to switch it off.
  E. History - month-by-month Google News searches for the years in HISTORY_YEARS.
data/feed_status.json records, for every source, how it was read in this run, whether it worked and
how many items it gave.
Optional translation of Polish items: GitHub secrets AZURE_TRANSLATOR_KEY / AZURE_TRANSLATOR_REGION."""
import json, os, re, sys, time, hashlib, html, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone, date
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, quote

FETCHER_VERSION = "v13.4"
OUT = Path(__file__).resolve().parent.parent / "data" / "signals.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) PolandPowerPulse/10.0 (news monitor)",
      "Accept": "text/html,application/xhtml+xml,application/rss+xml,application/atom+xml,application/xml;q=0.9,*/*;q=0.8",
      "Accept-Language": "pl,en;q=0.8"}
sys.path.insert(0, str(Path(__file__).resolve().parent))
import scope as SC  # v13: the one shared scope test
import translator as TRN  # v13: verified Polish -> English
import headline as HL  # v13.4: rule-based headline fallback
EXCLUDED_FILE = OUT.parent / "ai_rewrites.json"  # v13: items the AI judged irrelevant (never re-added)
STATUS = OUT.parent / "feed_status.json"
WATCH = OUT.parent / "site_watch.json"
USE_GOOGLE_NEWS = True
WORKERS = 16
TIMEOUT = 12
DIRECT_BUDGET = 6 * 60
MODE = (os.environ.get("PPP_MODE") or "live").strip().lower()  # "live" (default) or "history"
HISTORY_BUDGET = int(os.environ.get("PPP_HISTORY_MINUTES") or ("12" if MODE == "history" else "4")) * 60  # v13.2: 15 -> 12
RUN_BUDGET = (11 * 60) + (0 if MODE == "history" else HISTORY_BUDGET)
TRANSLATE_PER_RUN = int(os.environ.get("PPP_TRANSLATE_PER_RUN") or "3000")
TRANSLATE_BUDGET = int(os.environ.get("PPP_TRANSLATE_MINUTES") or "7") * 60
STEP_LIMIT = 23 * 60  # v13.2: must stay below the workflow's 25-minute limit (was 28)
RUN_T0 = time.time()
COVERAGE_START = "2020-01-01"

# v13.2: which years are collected by the history search, and which years are kept out of the dashboard
# v13.4: every year from 2020 to today is collected and shown (2022 and 2023 are no longer skipped by default)
HISTORY_YEARS = sorted({int(y) for y in re.findall(r"\d{4}", os.environ.get("PPP_HISTORY_YEARS") or "")}
                       or range(2020, datetime.now(timezone.utc).year + 1))
SKIP_YEARS = set(re.findall(r"\d{4}", os.environ.get("PPP_SKIP_YEARS") or ""))
MAX_ITEMS = int(os.environ.get("PPP_MAX_ITEMS") or "0")  # v13.3: 0 = no overall limit (v13.2: 14000)
MAX_PER_YEAR = int(os.environ.get("PPP_MAX_PER_YEAR") or "0")  # v13.3: 0 = no per-year limit (v13.2: 2500)
MAX_AGE_DAYS = None
REDISCOVER_HOURS = 24

ENRICH_KEYS = ("source_text", "change_src", "capacity_text", "capacity_src",
               "delay_text", "delay_src", "enriched_at", "history",
               "summary_method", "summary_src", "sum_tries", "article_url",
               "source_basis", "source_via", "source_text_full", "alt_url", "paywalled", "facts_done",
               "summary_status", "summary_ai", "display_title", "display_method", "scope_status", "scope_by", "scope_why",
               "scope_sections_ai")

# ── A. DIRECT RSS FEEDS ─────────────────────────────────────────────────────
FEEDS = {
    "CEEnergyNews": "https://ceenergynews.com/feed/",
    "ESS News": "https://www.ess-news.com/feed/",
    "pv magazine": "https://www.pv-magazine.com/feed/",
    "Notes From Poland": "https://notesfrompoland.com/feed/",
    "Baltic Wind": "https://balticwind.eu/feed/",
    "Renewables Now": "https://renewablesnow.com/news/rss/",
    "World Nuclear News": "https://www.world-nuclear-news.org/rss",
    "offshoreWIND.biz": "https://www.offshorewind.biz/feed",
    "Energy-Storage.News": "https://www.energy-storage.news/feed/",
    "NucNet": "https://www.nucnet.org/feed.rss",
    "Briefs Finance": "https://www.briefs.co/feed/",
    "WysokieNapiecie.pl": "https://wysokienapiecie.pl/feed/",
    "CIRE": "https://www.cire.pl/rss/energetyka.xml",
    "CIRE Ciepłownictwo": "https://www.cire.pl/rss/cieplownictwo.xml",
    "Energetyka24": "https://energetyka24.com/_rss",
}
POLISH_FEEDS = {"WysokieNapiecie.pl", "CIRE", "CIRE Ciepłownictwo", "Energetyka24"}

# ── SOURCE REGISTRY ─────────────────────────────────────────────────────────
SOURCES = [
    ("PGE", "gkpge.pl", "official", "pl", "pl-official"),
    ("ORLEN", "orlen.pl", "official", "pl", "pl-official"),
    ("Energa", "energa.pl", "official", "pl", "pl-official"),
    ("Enea", "enea.pl", "official", "pl", "pl-official"),
    ("TAURON", "tauron.pl", "official", "pl", "pl-official"),
    ("Polenergia", "polenergia.pl", "official", "pl", "pl-official"),
    ("PEJ", "pej.pl", "official", "pl", "pl-official"),
    ("Baltic Power", "balticpower.pl", "official", "pl", "pl-official"),
    ("ENGIE Polska", "engie-polska.pl", "official", "pl", "pl-official2"),
    ("Energa Storage", "energastorage.pl", "official", "pl", "pl-official2"),
    ("Energa-Operator", "energa-operator.pl", "official", "pl", "pl-official2"),
    ("VSB Energie Odnawialne Polska", "vsb.energy", "official", "pl", "pl-official2"),
    ("OSGE (ORLEN Synthos Green Energy)", "osge.com", "official", "pl", "pl-official2"),
    ("URE", "ure.gov.pl", "official", "pl", "pl-gov"),
    ("PSE", "pse.pl", "official", "pl", "pl-gov"),
    ("Ministry of Energy", "gov.pl/web/energia", "official", "pl", "pl-gov"),
    ("Ministry of Climate and Environment", "gov.pl/web/klimat", "official", "pl", "pl-gov"),
    ("Polish Government", "gov.pl/web/aktywa-panstwowe", "official", "pl", "pl-gov"),
    ("Chancellery of the Prime Minister (KPRM)", "gov.pl/web/premier", "official", "pl", "pl-gov"),
    ("Polish Government", "gov.pl", "official", "pl", "fallback"),
    ("RWE", "rwe.com", "official", "en", "int-official"),
    ("Equinor", "equinor.com", "official", "en", "int-official"),
    ("Ørsted", "orsted.com", "official", "en", "int-official"),
    ("TotalEnergies", "totalenergies.com", "official", "en", "int-official"),
    ("EDP Renewables", "edp.com", "official", "en", "int-official"),
    ("Fortum", "fortum.com", "official", "en", "int-official"),
    ("Axpo", "axpo.com", "official", "en", "int-official"),
    ("Westinghouse", "westinghousenuclear.com", "official", "en", "int-official"),
    ("GE Vernova", "gevernova.com", "official", "en", "int-official2"),
    ("Northland Power", "northlandpower.com", "official", "en", "int-official2"),
    ("Ocean Winds", "oceanwinds.com", "official", "en", "int-official2"),
    ("European Energy", "europeanenergy.com", "official", "en", "int-official2"),
    ("Actis", "act.is", "official", "en", "int-official2"),
    ("AtkinsRéalis", "atkinsrealis.com", "official", "en", "int-official2"),
    ("Valmet", "valmet.com", "official", "en", "int-official2"),
    ("Van Oord", "vanoord.com", "official", "en", "int-official2"),
    ("KKR", "kkr.com", "official", "en", "int-official3"),
    ("DRI", "dri-energy.com", "official", "en", "int-official3"),
    ("Litgrid", "litgrid.eu", "official", "en", "int-official3"),
    ("EIB", "eib.org", "official", "en", "int-official3"),
    ("EXIM", "exim.gov", "official", "en", "int-official3"),
    ("European Commission", "ec.europa.eu", "official", "en", "int-official3"),
    ("EUR-Lex (Official Journal of the EU)", "eur-lex.europa.eu", "official", "en", "int-official3"),
    ("Better Energy", "betterenergy.com", "official", "en", "int-official3"),
    ("Enefit", "enefit.com", "official", "en", "int-official3"),
    ("Bankier.pl (ZE PAK ESPI report)", "bankier.pl", "general", "pl", "pl-press"),
    ("PAP Biznes", "biznes.pap.pl", "specialist", "pl", "pl-press"),
    ("StrefaInwestorow.pl (PAP Biznes)", "strefainwestorow.pl", "specialist", "pl", "pl-press"),
    ("wnp.pl", "wnp.pl", "specialist", "pl", "pl-press"),
    ("Gramwzielone.pl", "gramwzielone.pl", "specialist", "pl", "pl-press"),
    ("Polskie Radio", "polskieradio.pl", "general", "pl", "pl-press2"),
    ("Radio Gdańsk", "radiogdansk.pl", "general", "pl", "pl-press2"),
    ("Wodne Sprawy", "wodnesprawy.pl", "specialist", "pl", "pl-press2"),
    ("PSME", "psme.org.pl", "specialist", "pl", "pl-press2"),
    ("Forum Energii", "forum-energii.eu", "specialist", "pl", "pl-press2"),
    ("CEO.com.pl", "ceo.com.pl", "general", "pl", "pl-press2"),
    ("Reuters", "reuters.com", "general", "en", "int-press"),
    ("MarketScreener", "marketscreener.com", "general", "en", "int-press"),
    ("Euronews", "euronews.com", "general", "en", "int-press"),
    ("Yahoo News", "yahoo.com", "general", "en", "int-press"),
    ("Warsaw Business Journal", "wbj.pl", "general", "en", "int-press"),
    ("Poland Insight", "polandinsight.com", "general", "en", "int-press"),
    ("Poland-24", "poland-24.com", "general", "en", "int-press"),
    ("UA.NEWS", "ua.news", "general", "en", "int-press"),
    ("Clean Energy Wire", "cleanenergywire.org", "specialist", "en", "int-press2"),
    ("Enlit World", "enlit.world", "specialist", "en", "int-press2"),
    ("Riviera", "rivieramm.com", "specialist", "en", "int-press2"),
    ("inspiratia", "inspiratia.com", "specialist", "en", "int-press2"),
    ("Industry Alarm", "industryalarm.eu", "specialist", "en", "int-press2"),
    ("Best Magazine", "bestmag.co.uk", "specialist", "en", "int-press2"),
    ("Energy Drink (BiznesAlert)", "energydrink.today", "specialist", "en", "int-press2"),
    ("Briefs Finance", "briefs.co", "general", "en", "int-press2"),
    ("Dentons", "dentons.com", "general", "en", "int-law"),
    ("CMS", "cms.law", "general", "en", "int-law"),
    ("SSW", "ssw.solutions", "general", "en", "int-law"),
    ("CEEnergyNews", "ceenergynews.com", "specialist", "en", "rss"),
    ("ESS News", "ess-news.com", "specialist", "en", "rss"),
    ("pv magazine", "pv-magazine.com", "specialist", "en", "rss"),
    ("Notes From Poland", "notesfrompoland.com", "general", "en", "rss"),
    ("Baltic Wind", "balticwind.eu", "specialist", "en", "rss"),
    ("Renewables Now", "renewablesnow.com", "specialist", "en", "rss"),
    ("World Nuclear News", "world-nuclear-news.org", "specialist", "en", "rss"),
    ("offshoreWIND.biz", "offshorewind.biz", "specialist", "en", "rss"),
    ("Energy-Storage.News", "energy-storage.news", "specialist", "en", "rss"),
    ("NucNet", "nucnet.org", "specialist", "en", "rss"),
    ("WysokieNapiecie.pl", "wysokienapiecie.pl", "specialist", "pl", "rss"),
    ("CIRE", "cire.pl", "specialist", "pl", "rss"),
    ("Energetyka24", "energetyka24.com", "specialist", "pl", "rss"),
    ("PGE Dystrybucja", "pgedystrybucja.pl", "official", "pl", "pl-official3"),
    ("TAURON Dystrybucja", "tauron-dystrybucja.pl", "official", "pl", "pl-official3"),
    ("ZE PAK", "zepak.com.pl", "official", "pl", "pl-official3"),
    ("GAZ-SYSTEM", "gaz-system.pl", "official", "pl", "pl-official3"),
    ("Polimex Mostostal", "polimex-mostostal.pl", "official", "pl", "pl-official3"),
    ("Budimex", "budimex.pl", "official", "pl", "pl-official3"),
    ("LG Energy Solution Wrocław", "lgensol.pl", "official", "pl", "pl-official3"),
    ("Synthos", "synthosgroup.com", "official", "pl", "pl-official3"),
    ("TGE", "tge.pl", "official", "pl", "pl-gov2"),
    ("GPW (ESPI/EBI)", "gpw.pl", "official", "pl", "pl-gov2"),
    ("UOKiK", "uokik.gov.pl", "official", "pl", "pl-gov2"),
    ("RCL (Government Legislation Centre)", "legislacja.gov.pl", "official", "pl", "pl-gov2"),
    ("NIK", "nik.gov.pl", "official", "pl", "pl-gov2"),
    ("Urząd Morski w Gdyni", "umgdy.gov.pl", "official", "pl", "pl-gov2"),
    ("Zarządca Rozliczeń", "zrsa.pl", "official", "pl", "pl-gov2"),
    ("ARE", "are.waw.pl", "official", "pl", "pl-gov2"),
    ("PAA", "gov.pl/web/paa", "official", "pl", "pl-gov3"),
    ("GDOŚ", "gov.pl/web/gdos", "official", "pl", "pl-gov3"),
    ("NFOŚiGW", "gov.pl/web/nfosigw", "official", "pl", "pl-gov3"),
    ("RES contact point", "gov.pl/web/kontaktoze", "official", "pl", "pl-gov3"),
    ("RDOŚ", "gov.pl/web/rdos-gdansk", "official", "pl", "pl-gov3"),
    ("Sejm", "sejm.gov.pl", "official", "pl", "pl-gov3"),
    ("PSEW", "psew.pl", "specialist", "pl", "pl-assoc"),
    ("PIGEOR", "pigeor.pl", "specialist", "pl", "pl-assoc"),
    ("PSF (Polish PV Association)", "stowarzyszeniepv.pl", "specialist", "pl", "pl-assoc"),
    ("IGCP", "igcp.org.pl", "specialist", "pl", "pl-assoc"),
    ("Instrat", "instrat.pl", "specialist", "pl", "pl-assoc"),
    ("WiseEuropa", "wise-europa.eu", "specialist", "pl", "pl-assoc"),
    ("Instytut Reform", "ireform.eu", "specialist", "pl", "pl-assoc"),
    ("Globenergia.pl", "globenergia.pl", "specialist", "pl", "pl-press3"),
    ("Teraz Środowisko", "teraz-srodowisko.pl", "specialist", "pl", "pl-press3"),
    ("BiznesAlert.pl", "biznesalert.pl", "specialist", "pl", "pl-press3"),
    ("ISBnews", "isbnews.pl", "specialist", "pl", "pl-press3"),
    ("Biznes24 (ISBnews)", "biznes24.pl", "specialist", "pl", "pl-press3"),
    ("Stockwatch.pl", "stockwatch.pl", "specialist", "pl", "pl-press3"),
    ("Rzeczpospolita", "rp.pl", "general", "pl", "pl-press3"),
    ("Iberdrola", "iberdrola.com", "official", "en", "int-official4"),
    ("Greenvolt", "greenvolt.com", "official", "en", "int-official4"),
    ("Qair", "qair.energy", "official", "en", "int-official4"),
    ("Statkraft", "statkraft.com", "official", "en", "int-official4"),
    ("R.Power", "r.power", "official", "en", "int-official4"),
    ("Lightsource bp", "lightsourcebp.com", "official", "en", "int-official4"),
    ("EDPR investors", "edpr-investors.com", "official", "en", "int-official4"),
    ("PPC", "ppcgroup.com", "official", "en", "int-official4"),
    ("Tavion", "tavion.se", "official", "en", "int-official4"),
    ("European Commission (commission.europa.eu)", "commission.europa.eu", "official", "en", "int-official4"),
    ("reNEWS", "renews.biz", "specialist", "en", "int-press3"),
    ("PV Tech", "pv-tech.org", "specialist", "en", "int-press3"),
    ("Nuclear Engineering International", "neimagazine.com", "specialist", "en", "int-press3"),
    ("Enerdata", "enerdata.net", "specialist", "en", "int-press3"),
    ("Utility Dive", "utilitydive.com", "specialist", "en", "int-press3"),
    ("SeeNews", "seenews.com", "specialist", "en", "int-press3"),
    ("Puls Biznesu", "pb.pl", "general", "pl", "pl-press4"),
    ("Business Insider Polska", "businessinsider.com.pl", "general", "pl", "pl-press4"),
    ("Dziennik Ustaw", "dziennikustaw.gov.pl", "official", "pl", "pl-press4"),
    ("Recharge", "rechargenews.com", "specialist", "en", "int-press4"),
    ("Windpower Monthly", "windpowermonthly.com", "specialist", "en", "int-press4"),
    ("Montel", "montelnews.com", "specialist", "en", "int-press4"),
    ("ICIS", "icis.com", "specialist", "en", "int-press4"),
    ("Bloomberg", "bloomberg.com", "general", "en", "int-press4"),
    ("ENTSO-E", "entsoe.eu", "official", "en", "int-press4"),
    ("ACER", "acer.europa.eu", "official", "en", "int-press4"),
]

NOT_MONITORED = [
    ("TED — EU tenders", "Procurement database - needs the TED Search API, not a news page"),
    ("e-Zamówienia / BZP", "Procurement database - needs its own API, not a news page"),
    ("Sejm API & ELI", "Legislative database - the Sejm news pages are read instead"),
]

# v13.2: repaired - every value is a LIST of page addresses
NEWS_PAGES = {
    "gkpge.pl": ["https://www.gkpge.pl/en/for-investors/current-reports", "https://www.gkpge.pl/media"],
    "enea.pl": ["https://ir.enea.pl/en", "https://www.enea.pl/pl/grupa-enea/o-grupie/aktualnosci"],
    "energa.pl": ["https://media.energa.pl/"],
    "orlen.pl": ["https://www.orlen.pl/en/about-the-company/media/press-releases"],
    "tauron.pl": ["https://media.tauron.pl/komunikaty-prasowe"],
    "pej.pl": ["https://pej.pl/en/press-center/news/"],
    "polenergia.pl": ["https://www.polenergia.pl/aktualnosci/", "https://www.polenergia.pl/en/news-2/"],
    "balticpower.pl": ["https://balticpower.pl/en/"],
    "ure.gov.pl": ["https://www.ure.gov.pl/pl/urzad/informacje-ogolne/aktualnosci", "https://www.ure.gov.pl/en/communication/news"],
    "pse.pl": ["https://www.pse.pl/aktualnosci", "https://www.pse.pl/aktualnosci-rynku-mocy"],
    "gov.pl/web/energia": ["https://www.gov.pl/web/energia/wiadomosci"],
    "gov.pl/web/klimat": ["https://www.gov.pl/web/klimat/wiadomosci"],
    "gov.pl/web/aktywa-panstwowe": ["https://www.gov.pl/web/aktywa-panstwowe/wiadomosci"],
    "gov.pl/web/premier": ["https://www.gov.pl/web/premier/wydarzenia"],
    "gov.pl/web/paa": ["https://www.gov.pl/web/paa/wiadomosci"],
    "gov.pl/web/gdos": ["https://www.gov.pl/web/gdos/wiadomosci"],
    "gov.pl/web/nfosigw": ["https://www.gov.pl/web/nfosigw/wiadomosci"],
    "gov.pl/web/kontaktoze": ["https://www.gov.pl/web/kontaktoze/wiadomosci"],
    "gov.pl/web/rdos-gdansk": ["https://www.gov.pl/web/rdos-gdansk/wiadomosci"],
    "uokik.gov.pl": ["https://uokik.gov.pl/aktualnosci"],
    "zepak.com.pl": ["https://ri.zepak.com.pl/en/"],
    "tge.pl": ["https://tge.pl/aktualnosci"],
    "gpw.pl": ["https://www.gpw.pl/komunikaty"],
    "sejm.gov.pl": ["https://www.sejm.gov.pl/"],
    "osge.com": ["https://osge.com/en/"],
    "betterenergy.com": ["https://betterenergy.com/"],
    "enefit.com": ["https://www.enefit.com/en"],
}
NAV = re.compile(r"cookie|privacy|prywatno|polityka|regulamin|kontakt|contact|login|zaloguj|newsletter|kariera|career|"
                 r"sitemap|mapa strony|\brss\b|facebook|linkedin|twitter|youtube|instagram|deklaracja dost|accessibility", re.I)
PAID = {"Renewables Now", "PAP Biznes", "inspiratia", "Reuters", "MarketScreener", "Riviera", "NucNet",
        "Puls Biznesu", "Recharge", "Windpower Monthly", "Montel", "ICIS", "Bloomberg"}

# ── v10: ADDITIONAL SOURCES (config/additional_feed_sources.json) ───────────
EXTRA_CFG = Path(__file__).resolve().parent.parent / "config" / "additional_feed_sources.json"
EXTRA_GN_DAYS = 14
EXTRA_GN_WORKERS = 8
EXTRA = []
EXTRA_REF = []
EXTRA_GN = []
EXTRA_SKIP = {}


def load_extra():
    """v10: adds every live source in the config file to the registry, the feeds and the news pages."""
    if not EXTRA_CFG.exists():
        print(f"Additional sources: {EXTRA_CFG} not found - only the built-in sources are checked")
        return
    try:
        cfg = json.loads(EXTRA_CFG.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"Additional sources: could not read {EXTRA_CFG.name}: {e}")
        return
    have_sites = {site for _, site, *_ in SOURCES}
    feed_hosts = {host(u) for u in FEEDS.values()}
    for s in cfg.get("sources", []):
        if not s.get("live"):
            EXTRA_REF.append(s); continue
        EXTRA.append(s)
        name, tier, lang = s["name"], s.get("tier", "specialist"), s.get("lang", "en")
        if s.get("paid"):
            PAID.add(name)
        doms = s.get("domains") or []
        for i, d in enumerate(doms):
            if d in have_sites:
                continue
            g = "extra" if (i == 0 and s.get("pages")) else "extra-id"
            SOURCES.append((name, d, tier, lang, g)); have_sites.add(d)
        if s.get("pages"):
            key = next((d for d in doms if any(host(p) == d.split("/")[0] or host(p).endswith("." + d.split("/")[0])
                                                 for p in s["pages"])), doms[0] if doms else None)
            if key:
                NEWS_PAGES[key] = list(dict.fromkeys(NEWS_PAGES.get(key, []) + s["pages"]))
                if key in have_sites and not any(x[1] == key and x[4] == "extra" for x in SOURCES):
                    for j, x in enumerate(SOURCES):
                        if x[1] == key and x[4] in ("extra-id",):
                            SOURCES[j] = x[:4] + ("extra",)
        for u in s.get("rss", []):
            if host(u) not in feed_hosts:
                FEEDS[name] = u; feed_hosts.add(host(u))
                if lang == "pl":
                    POLISH_FEEDS.add(name)
        for u in s.get("google_news", []):
            accept_any = "site%3A" not in u and "site:" not in u
            EXTRA_GN.append((name, u, lang, accept_any, tier))
        if not (s.get("rss") or s.get("pages") or s.get("google_news")):
            EXTRA_SKIP[name] = "only an API endpoint in the workbook (needs API integration) - not fetched"
    print(f"Additional sources: {len(EXTRA)} live ({len(EXTRA_GN)} Google News searches, "
          f"{sum(len(s.get('pages', [])) for s in EXTRA)} news pages, {sum(len(s.get('rss', [])) for s in EXTRA)} RSS) · "
          f"{len(EXTRA_REF)} reference-only")


def gn_window(url, days):
    """v10: adds a 'when:<n>d' limit to a Google News search URL unless it already has one."""
    if "when%3A" in url or "when:" in url:
        return url
    p = urlsplit(url)
    q = [(k, v + f" when:{days}d") if k == "q" else (k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)]
    return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))


# ── B. GOOGLE NEWS GROUPS ───────────────────────────────────────────────────
KW_PL = '(energia OR energetyka OR elektrownia OR "magazyn energii" OR wiatrowa OR fotowoltaika OR jądrowa OR ciepłownia OR "rynek mocy" OR OZE OR gaz OR węgiel OR "ceny energii" OR "centra danych" OR sieć)'
KW_POLAND = "(Poland OR Polish OR Polska)"
KW_EN = "(Poland OR Polish) (energy OR power OR electricity OR wind OR solar OR battery OR storage OR nuclear OR gas OR LNG OR coal OR grid OR heat OR \"data centre\" OR \"data center\")"
GROUP_KW = {"pl-official": "", "pl-official2": "", "pl-gov": KW_PL, "int-official": KW_POLAND,
            "int-official2": KW_POLAND, "int-official3": KW_POLAND, "pl-press": KW_PL, "pl-press2": KW_PL,
            "int-press": KW_EN, "int-press2": KW_EN, "int-law": KW_EN,
            "pl-official3": KW_PL, "pl-gov2": KW_PL, "pl-gov3": KW_PL, "pl-assoc": "", "pl-press3": KW_PL,
            "int-official4": KW_POLAND, "int-press3": KW_EN, "pl-press4": KW_PL, "int-press4": KW_EN}


def gnews_url(sites, kw, lang):
    q = "(" + " OR ".join("site:" + s for s in sites) + ")" + (" " + kw if kw else "") + " when:7d"
    loc = "hl=pl&gl=PL&ceid=PL:pl" if lang == "pl" else "hl=en-GB&gl=GB&ceid=GB:en"
    return "https://news.google.com/rss/search?q=" + quote(q) + "&" + loc


def build_groups():
    groups = {}
    for name, site, tier, lang, g in SOURCES:
        if g in ("rss", "fallback") or g.startswith("extra"):
            continue
        groups.setdefault(g, {"sites": [], "lang": lang})["sites"].append(site)
    return {g: gnews_url(v["sites"], GROUP_KW.get(g, ""), v["lang"]) for g, v in groups.items()}


def host(url):
    return urlsplit(url or "").netloc.lower().removeprefix("www.")


def lookup(url):
    """Registry entry for a URL (longest matching site wins), else None."""
    h, p = host(url), (urlsplit(url or "").path.lower() or "/")
    best = None
    for name, site, tier, lang, g in SOURCES:
        s_host, _, s_path = site.partition("/")
        if (h == s_host or h.endswith("." + s_host)) and p.startswith("/" + s_path if s_path else "/"):
            if best is None or len(site) > len(best[1]):
                best = (name, site, tier, lang, g)
    return best


TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|mc_cid|mc_eid|igshid|ref|ref_src|cmpid|at_.*|wt_.*)$", re.I)


def clean_link(url):
    try:
        p = urlsplit((url or "").strip())
        q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)]
        return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))
    except Exception:
        return (url or "").strip()


# ── 1. COMPANY TAGS (scope itself is decided by scope.py) ───────────────────
COS = {"PGE": r"\bpge\b", "ENEA": r"\benea\b", "ENERGA": r"energa", "ORLEN": r"orlen", "TAURON": r"tauron",
       "ZEPAK": r"ze pak", "PEJ": r"\bpej\b|polskie elektrownie j", "POLENERGIA": r"polenergia",
       "AXPO": r"\baxpo\b", "ENGIE": r"\bengie\b", "FORTUM": r"fortum", "EQUINOR": r"equinor",
       "ORSTED": r"ørsted|orsted", "RWE": r"\brwe\b", "TOTAL": r"totalenergies", "EDPR": r"\bedpr?\b",
       "IBERDROLA": r"iberdrola"}

SECTIONS = [
    ("A", "Policy & market design", re.compile(r"law|act\b|bill|amend|regulat|ustaw|rozporz|consultation|konsultac|sejm|senat|minist|government|rząd|rzad|president|prezydent|tribunal|trybunał|ure\b|tariff|taryf|price (cap|freeze)|capacity market|rynek mocy|rynku mocy|\bcfd\b|state aid|pomoc publiczn|auction|aukcj|necp|kpeik|pep ?2040|\bets\b|cbam|modernisation fund|\bkpo\b|nfoś|nfos|court|sąd|uokik|support scheme|derogation", re.I)),
    ("B", "Thermal generation & nuclear", re.compile(r"ccgt|ocgt|peaker|gas[- ]fired|gas engine|\bchp\b|cogenerat|kogenera|elektrociepł|\bcoal\b|lignite|węgl|wegl|nuclear|jądrow|atomow|\bsmr\b|bwrx|ap1000|reactor|reaktor|\bnabe\b|\blng\b|fsru|baltic pipe|gaz-system|turbine island|outage", re.I)),
    ("C", "Storage & renewables", re.compile(r"batter|\bbess\b|storage|magazyn|solar|\bpv\b|fotowolt|wind|wiatr|offshore|onshore|hydro|pumped|biomass|biomas|biogas|biogaz|biomethane|biometan|hydrogen|wodór|wodor|geotherm|\bppa\b|renewabl|odnawialn|\boze\b|repower", re.I)),
    ("D", "Company & transaction signals", re.compile(r"acqui|sale|sells?|sold|buy|stake|merger|takeover|przejęc|sprzeda|fid\b|financ|loan|bond|obligac|kredyt|results|ebitda|profit|zysk|dividend|dywidend|ceo|prezes|board|zarząd|zarzad|appoint|dismiss|strategy|strategi|contract|umow|epc|tender|przetarg|joint venture|partnership|mou|rating", re.I)),
    ("E", "Infrastructure & system development", re.compile(r"\bgrid\b|sieci|transmission|przesył|distribution|dystrybuc|substation|interconnect|connection|przyłącz|przylacz|district heating|ciepłown|cieplown|gas grid|gazociąg|pipeline|digitali", re.I)),
    ("F", "Demand & flexibility", re.compile(r"data cent|centr\w* danych|smart meter|licznik|\bev\b|electric vehicle|elektromobil|charging|ładowar|ladowar|retail|sprzedaż energii|demand|popyt|zużycie|flexibilit|elastyczn|\bdsr\b|demand response|behind-the-meter|prosument|prosumer|aggregat|agregat|industrial", re.I)),
    ("G", "Competitiveness & just transition", re.compile(r"just transition|sprawiedliw\w* transformac|mining|górnict|gornict|kopaln|miner|bogdanka|\bpgg\b|employment|jobs|zatrudn|vulnerable|ubóstw|ubostw|bon energetyczn|energy poverty|competitiv|konkurencyjn|imported coal|import\w* węgl", re.I)),
    ("H", "Market data & system operations", re.compile(r"price spike|negative price|ujemn\w* cen|day-ahead|intraday|\btge\b|forward|demand record|rekord|reserve margin|curtail|redispatch|blackout|awari|outage|cross-border flow|import record|export record|cyber|sabotage|sabotaż|emergency|przywołani", re.I)),
    ("I", "Adjacent sectors affecting power", re.compile(r"\blng\b|gas market|rynek gazu|heat pump|pomp\w* ciepła|electric boiler|steel|stal|chemic|chemiczn|fertili|nawoz|azoty|kghm|hydrogen|wodór|e-fuel|interest rate|stopy procentowe|green bond|charging", re.I)),
]
HIGH = re.compile(r"\b(decid|decision|decyzj|award|wins?|won|granted|fid\b|final investment|permit|pozwoleni|licen[cs]|koncesj|auction result|wyniki aukcji|adopt|signed into law|passes|passed|uchwal|przyjął|acqui|takeover|merger|squeeze|sells?|sold|sale of|buys?|bought|przejęc|financ|loan|financial close|kredyt|commission|first power|first electricity|commercial operation|rozruch|cancel|anulow|delay|opóźni|postpone|withdr|terminat|suspend|insolven|restructur)", re.I)
MEDIUM = re.compile(r"\b(announc|plan|draft|projekt ustawy|consultation|konsultac|tender|przetarg|mou\b|memorand|letter of intent|list intencyjn|pipeline|study|studium|analiz|intend|zamierza|propos|aims? to|seeks?|applies|application|wniosek)", re.I)
LOW = re.compile(r"\b(opinion|op-ed|comment|felieton|komentarz|analysis|forecast|prognoz|outlook|interview|wywiad|explainer|podcast|webinar|conference|konferencj|weekly|monthly|podsumowanie|przegląd|rumou?r|reportedly|weighs?|considers?|mulls?)", re.I)


def scope_tags(title, summary=""):
    t = f"{title or ''} {summary or ''}"
    secs = [k for k, _, rx in SECTIONS if rx.search(t)]
    if LOW.search(title or ""):
        pr = "Low"
    elif HIGH.search(title or ""):
        pr = "High"
    elif MEDIUM.search(title or "") or secs:
        pr = "Medium"
    else:
        pr = "Low"
    if not secs:
        pr = "Low"
    return pr, secs


# ── 2. SOURCE PRIORITY ──────────────────────────────────────────────────────
PAYWALL_PATH = re.compile(r"wysokienapiecie\.pl/ole/", re.I)


def is_paid(item_or_url):
    if isinstance(item_or_url, dict):
        if item_or_url.get("publisher") in PAID:
            return True
        url = item_or_url.get("source_url") or item_or_url["links"][0]["url"]
    else:
        url = item_or_url
        r = lookup(url)
        if r and r[0] in PAID:
            return True
    return bool(PAYWALL_PATH.search(url or ""))


def source_rank(item):
    """1 official · 2 free specialist · 3 free general · 4 paid specialist · 5 paid general"""
    tier = item.get("tier")
    if not tier:
        r = lookup(item.get("source_url") or item["links"][0]["url"])
        tier = r[2] if r else "general"
    if tier == "official":
        return 1
    base = 2 if tier == "specialist" else 3
    return base + 2 if is_paid(item) else base


# ── 3. TRANSLATION ──────────────────────────────────────────────────────────
def translator_name():
    return TRN.name()


def translate(texts):
    """v13: verified Polish -> English (see translator.py). A text that could not be translated reliably comes back as None."""
    return TRN.translate(texts)


# ── 4. DUPLICATE DETECTION ──────────────────────────────────────────────────
SYN = [(r"\bstations?\b", "plant"), (r"\bplants?\b", "plant"), (r"\bnpp\b", "nuclear plant"),
       (r"\b(signs|signed|signing|inks|inked)\b", "sign"), (r"\b(deal|pact|accord|agreement)s?\b", "agreement"),
       (r"\b(sells?|sold|selling|offloads?|divests?|weighs sale|considers sale|eyes sale)\b", "sell"),
       (r"\b(buys?|bought|acquires?|acquired|snaps up)\b", "buy"),
       (r"\b(orders|ordered|ordering)\b", "order"), (r"\b(places|placed|placing)\b", "place"),
       (r"\b(announces|announced|unveils)\b", "announce"), (r"\b(plans|planned|planning)\b", "plan"),
       (r"\b(operations|business|assets|portfolio)\b", "assets"),
       (r"\bjoint venture\b|\bshareholders?['’]? agreement\b|\bjv\b", "jointventure"),
       (r"\bpolska grupa energetyczna\b", "pge"), (r"\bpolskie elektrownie j[aą]drowe\b", "pej"),
       (r"\b(polish|poland['’]s|poland)\b", "")]
STOP = set("the and for with from into over under that this these those has have had its their about after before "
           "will would could more than also new on of in to a an by at as is are was were be been it".split())
GENERIC = {"poland", "polish", "energy", "power", "group", "first", "new", "baltic", "europe", "offshore", "wind",
           "solar", "battery", "storage", "nuclear", "project", "projects", "plant", "farm", "auction", "contract",
           "report", "reportedly"}
FIG = re.compile(r"\d+(?:[.,]\d+)?\s?(?:mw|mwh|gw|gwh|twh|bn|billion|million|zł|pln|eur|€|\$)", re.I)


def canon(url):
    p = urlsplit(url or "")
    return (p.netloc.lower().removeprefix("www.") + p.path.rstrip("/")).lower()


_WCACHE = {}


def words(t):
    w = _WCACHE.get(t)
    if w is not None:
        return w
    if len(_WCACHE) > 50000:
        _WCACHE.clear()
    _WCACHE[t] = w = _words(t)
    return w


def _words(t):
    x = " " + (t or "").lower() + " "
    for rx, rep in SYN:
        x = re.sub(rx, rep, x)
    return {w for w in re.sub(r"[^a-z0-9ąćęłńóśźż ]", " ", x).split() if len(w) > 2 and w not in STOP}


def jacc(a, b):
    i = len(a & b)
    return i / max(1, len(a | b)), i


def lead_name(title):
    for w in re.findall(r"[A-ZĄĆĘŁŃÓŚŹŻ][\wąćęłńóśźż.\-]{2,}", " ".join((title or "").split()[:2])):
        if w.lower() not in GENERIC:
            return w.lower()
    return ""


def _ord(x):
    if x.get("_ordd") != x["date"]:
        x["_ord"], x["_ordd"] = date.fromisoformat(x["date"]).toordinal(), x["date"]
    return x["_ord"]


def days(a, b):
    return abs(_ord(a) - _ord(b))


def _norm_title(t):
    """Headline without the trailing ' - Publisher' / ' | Publisher', pending-translation tag, case and punctuation."""
    t = re.sub(r"\s+\[English translation pending\]\s*$", "", t or "")
    t = re.sub(r"\s+[-–—|]\s+[^-–—|]{2,40}$", "", t)
    return re.sub(r"[^a-z0-9ąćęłńóśźż]+", " ", t.lower()).strip()


def same_event(a, b):
    d = days(a, b)
    if d > 14:
        return ""
    if canon(a["links"][0]["url"]) == canon(b["links"][0]["url"]):
        return "R1 same article URL"
    ta, tb = _norm_title(a.get("title_pl") or a["title"]), _norm_title(b.get("title_pl") or b["title"])
    if d <= 45 and len(ta) > 25 and ta == tb:
        return "R0 identical headline"
    ea, eb = _norm_title(a["title"]), _norm_title(b["title"])
    if d <= 45 and len(ea) > 25 and ea == eb:
        return "R0 identical headline (English)"
    wa, wb = words(a["title"]), words(b["title"])
    j, n = jacc(wa, wb)
    if j >= 0.6:
        return "R2 near-identical headline"
    if a.get("title_pl") and b.get("title_pl"):        # v13.4: original Polish headlines of translated items
        j0, n0 = jacc(words(a["title_pl"]), words(b["title_pl"]))
        if j0 >= 0.6 and n0 >= 3:
            return "R2 near-identical headline (Polish original)"
    if d > 3:
        return ""
    if j >= 0.5 and n >= 3:
        return "R6 same event wording"
    sa, sb = words(a["title"] + " " + a["summary"]), words(b["title"] + " " + b["summary"])
    j2, n2 = jacc(sa, sb)
    if j2 >= 0.30 and n2 >= 4:
        return "R6 same event content"
    la, lb = lead_name(a["title"]), lead_name(b["title"])
    if la and la == lb and j >= 0.12:
        return "R3 same company leads both headlines"
    figs = {f.replace(" ", "").lower() for f in FIG.findall(a["title"] + " " + a["summary"])} & \
           {f.replace(" ", "").lower() for f in FIG.findall(b["title"] + " " + b["summary"])}
    co = (set(a["cos"]) & set(b["cos"])) - {"ALL"}
    if co and figs and j2 >= 0.12:
        return "R5 same company + same figure"
    return ""


def better(a, b):
    ra, rb = source_rank(a), source_rank(b)
    return ra < rb if ra != rb else a["date"] <= b["date"]


def merge(keep, drop):
    seen = {canon(l["url"]) for l in keep["links"]}
    for l in drop["links"]:
        if canon(l["url"]) not in seen:
            label = f'{drop["publisher"]} — also reported' + (" · subscription required" if is_paid(drop) else "")
            keep["links"].append({**l, "label": label})
            seen.add(canon(l["url"]))
    keep["links"] = keep["links"][:1] + sorted(keep["links"][1:], key=lambda l: "subscription" in l.get("label", ""))
    keep["date"] = min(keep["date"], drop["date"])
    for k in ENRICH_KEYS:
        if k not in keep and k in drop:
            keep[k] = drop[k]
    return keep


def dedupe(items):
    out = []
    for s in sorted(items, key=lambda s: (s["date"], s["id"])):
        lo = len(out)
        while lo > 0 and days(out[lo - 1], s) <= 14:
            lo -= 1
        for i in range(lo, len(out)):
            o = out[i]
            rule = same_event(o, s)
            if rule:
                keep, drop = (s, o) if better(s, o) else (o, s)
                out[i] = merge(keep, drop)
                print(f" DUPLICATE [{rule}] kept {keep['publisher']} · dropped {drop['publisher']}: {drop['title'][:70]}")
                break
        else:
            out.append(s)
    return out


# ── 5. TEXT CLEAN-UP ────────────────────────────────────────────────────────
BOILER = re.compile(r"(the post .{3,300}? appeared first on .{2,80}?\.?\s*$)|"
                    r"(\[\s*(…|\.\.\.|&hellip;)\s*\])|(\b(read more|continue reading|czytaj (więcej|dalej))\b.*$)", re.I)


def clean(t):
    t = html.unescape(html.unescape(re.sub(r"<[^>]+>", " ", t or "")))
    return re.sub(r"\s+", " ", t).strip()


def tidy(desc, max_words=60):
    d = BOILER.sub("", clean(desc)).strip(" .…")
    if not d:
        return ""
    sents = re.split(r"(?<=[.!?])\s+(?=[A-ZĄĆĘŁŃÓŚŹŻ0-9\"„])", d + ".")
    out, n = [], 0
    for s in sents:
        w = len(s.split())
        if out and n + w > max_words:
            break
        out.append(s); n += w
    text = " ".join(out).strip()
    if len(text.split()) > max_words:
        text = " ".join(text.split()[:max_words]).rstrip(",;:") + "…"
    return re.sub(r"\.\.$", ".", text)


def change_line(title, summary):
    first = re.split(r"(?<=[.!?])\s+", summary or "")[0] if summary else ""
    return first if first and first.endswith((".", "!", "?")) and 6 <= len(first.split()) <= 35 else title


def parse_date(s):
    s = (s or "").strip()
    try:
        return parsedate_to_datetime(s).astimezone(timezone.utc).strftime("%Y-%m-%d")
    except Exception:
        return s[:10] if re.match(r"\d{4}-\d{2}-\d{2}", s) else None


def year_allowed(d):
    """v13.2: False for items dated in a skipped year (default 2022 and 2023)."""
    return bool(d) and d[:4] not in SKIP_YEARS


# ── FETCH ───────────────────────────────────────────────────────────────────
ATOM = "{http://www.w3.org/2005/Atom}"


def feed_entries(root):
    """(title, link, description, date, element) for RSS <item> and Atom <entry>."""
    for it in root.iter("item"):
        yield (it.findtext("title"), it.findtext("link") or "", it.findtext("description"),
               it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date") or "", it)
    for it in root.iter(ATOM + "entry"):
        link = ""
        for l in it.findall(ATOM + "link"):
            if l.get("rel", "alternate") == "alternate" and l.get("href"):
                link = l.get("href"); break
        yield (it.findtext(ATOM + "title"), link, it.findtext(ATOM + "summary") or it.findtext(ATOM + "content"),
               it.findtext(ATOM + "published") or it.findtext(ATOM + "updated") or "", it)


def fetch(name, url, google=False, polish_feed=False, min_date=COVERAGE_START, accept_any=None):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        root = ET.fromstring(r.read())
    out, dropped = [], 0
    for title, link, desc, date_raw, it in feed_entries(root):
        title = clean(title)
        link = clean_link(link)
        desc = clean(desc)
        date_ = parse_date(date_raw)
        publisher, source_url, tier, lang = name, "", None, "pl" if polish_feed else "en"
        if google:
            src = it.find("source")
            src_name = clean(src.text) if src is not None else ""
            source_url = src.get("url", "") if src is not None else ""
            if src_name:
                title = re.sub(r"\s+-\s+" + re.escape(src_name) + r"\s*$", "", title)
            reg = lookup(source_url)
            if not reg and accept_any:
                reg = (src_name or host(source_url) or name, "", "general", accept_any[0], "extra")
            if not reg:
                continue
            publisher, _, tier, lang, _ = reg
            desc = "" if desc.startswith(title) else desc
        else:
            reg = lookup(link)
            if reg:
                tier = reg[2]
        if not (title and link and date_) or date_ < min_date:
            continue
        if not year_allowed(date_):  # v13.2: 2022 / 2023 are not collected
            continue
        hay = f"{title} {desc}"
        verdict, why = SC.judge(title, "", desc, lang, publisher)
        if verdict == "drop":
            dropped += 1
            print(f" OUT-OF-SCOPE ({publisher}): {title[:80]} [{why}]")
            continue
        cos = [k for k, rx in COS.items() if re.search(rx, hay, re.I)] or ["ALL"]
        item = {
            "id": "live-" + hashlib.md5(canon(link).encode()).hexdigest()[:10],
            "date": date_, "title": title,
            "summary": tidy(desc),
            "links": [{"label": f"{publisher} — article", "url": link,
                       "type": "official" if tier == "official" else "press"}],
            "source_url": source_url, "tier": tier,
            "cos": cos, "publisher": publisher, "lang": lang, "region": "National",
        }
        if is_paid(item):
            item["links"][0]["label"] += " · subscription required"
        item["priority"], item["scope_sections"] = scope_tags(title, item["summary"])
        item["scope_status"], item["scope_by"], item["scope_why"] = verdict, "rule", why
        out.append(item)
    return out, dropped


def add_translation(item, old, now=True):
    """now=False (history items): no translator call here - translate_pending() does it in batches."""
    if item["lang"] != "pl":
        item["change"] = change_line(item["title"], item["summary"])
        return item
    prev = old.get(item["id"])
    if prev and prev.get("translated"):
        for k in ("title", "title_pl", "summary", "summary_pl", "change", "translated"):
            if k in prev:
                item[k] = prev[k]
        return item
    if item["summary"]:
        item["summary_pl"], item["summary"] = item["summary"], ""
    res = translate([item["title"]] + ([item["summary_pl"]] if item.get("summary_pl") else [])) if now else None
    if res and res[0]:
        item["title_pl"], item["title"] = item["title"], res[0]
        item["translated"] = True
        if item.get("summary_pl") and len(res) > 1 and res[1]:
            item["summary"] = res[1]
    item["change"] = change_line(item["title"], item["summary"]) if item.get("translated") else item["title"]
    return item


def keep_enrichment(item, old):
    """Carry over everything enrich_signals.py and ai_rewrite.py wrote for this item on an earlier run."""
    prev = old.get(item["id"])
    if not prev:
        return item
    for k in ENRICH_KEYS:
        if k in prev:
            item[k] = prev[k]
    if prev.get("change_src") and prev.get("change"):
        item["change"] = prev["change"]
    if prev.get("summary_method") in ("article", "ai", "extract", "alternate-source") or prev.get("translated"):
        for k in ("summary", "summary_pl", "title", "title_pl", "translated"):
            if k in prev:
                item[k] = prev[k]
    if prev.get("article_url") and item.get("links"):
        item["links"][0]["url"] = prev["article_url"]
    return item


def headline_companies(s):
    h = f'{s.get("title", "")} {s.get("title_pl", "")}'
    return [k for k, rx in COS.items() if re.search(rx, h, re.I)]


# ── B. DIRECT WEBSITE READING ───────────────────────────────────────────────
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin
from datetime import timedelta

# v13.2: repaired regular expressions (two groups: link address + link text)
A_TAG = re.compile(r"""<a\b[^>]*?href\s*=\s*["']([^"']+)["'][^>]*>(.*?)</a>""", re.I | re.S)
LINK_TAG = re.compile(r"<link\b[^>]*>", re.I)
HREF = re.compile(r"""href\s*=\s*["']([^"']+)["']""", re.I)
NEWS_SECTION = re.compile(r"aktualno|wiadomo|komunikat|news|press|media|prasa|prasow|newsroom|raporty bie|current report|"
                          r"espi|insights|publikacj|ogłoszeni|ogloszeni", re.I)
URL_DATE = re.compile(r"(20\d\d)[/\-](\d{2})(?:[/\-](\d{2}))?")


def get_html(url):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read(3_000_000)
        charset = r.headers.get_content_charset() or "utf-8"
        return r.geturl(), raw.decode(charset, errors="replace")


def same_site(a, b):
    a, b = host(a), host(b)
    return a == b or a.endswith("." + b) or b.endswith("." + a)


def is_feed(url):
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            root = ET.fromstring(r.read(3_000_000))
        return any(True for _ in feed_entries(root))
    except Exception:
        return False


def find_feed(page_url, page):
    """RSS / Atom feed announced in the page head (<link rel="alternate" type="application/rss+xml">)."""
    for tag in LINK_TAG.findall(page):
        if re.search(r"alternate", tag, re.I) and re.search(r"rss\+xml|atom\+xml", tag, re.I):
            m = HREF.search(tag)
            if m:
                u = urljoin(page_url, html.unescape(m.group(1)))
                if not re.search(r"comments?/feed|/comments", u, re.I):
                    return u
    return None


def article_links(page_url, page):
    out, seen = [], set()
    for href, inner in A_TAG.findall(page):
        text = clean(re.sub(r"<[^>]+>", " ", inner))
        full = clean_link(urljoin(page_url, html.unescape(href.strip())))
        if not full.startswith("http") or full in seen or not same_site(full, page_url):
            continue
        path = urlsplit(full).path.rstrip("/")
        if len([x for x in path.split("/") if x]) < 2:
            continue
        if not (25 <= len(text) <= 300) or NAV.search(text) or NAV.search(path):
            continue
        seen.add(full)
        out.append((full, text))
    return out


def news_sections(page_url, page, limit=2):
    cands = []
    for href, inner in A_TAG.findall(page):
        text = clean(re.sub(r"<[^>]+>", " ", inner))
        full = clean_link(urljoin(page_url, html.unescape(href.strip())))
        if not full.startswith("http") or not same_site(full, page_url) or len(text) > 40:
            continue
        if NEWS_SECTION.search(text) or NEWS_SECTION.search(urlsplit(full).path):
            if not NAV.search(text) and full.rstrip("/") != page_url.rstrip("/"):
                cands.append(full)
    cands = sorted(set(cands), key=lambda u: (len(urlsplit(u).path), u))
    return cands[:limit]


def url_date(u):
    m = URL_DATE.search(urlsplit(u).path)
    if not m:
        return None
    y, mo, d = m.group(1), m.group(2), m.group(3) or "01"
    if not ("01" <= mo <= "12" and "01" <= d <= "31"):
        return None
    return f"{y}-{mo}-{d}"


def home_url(site):
    h, _, path = site.partition("/")
    return f"https://{'www.' if h.count('.') == 1 and h not in ('r.power', 'act.is', 'ua.news', 'cms.law') else ''}{h}/{path}"


def keep_headline(t, lang):
    return SC.judge(t, "", "", lang)[0] != "drop"


def read_site(src, state, now):
    """Reads ONE website directly. Returns (items, report)."""
    name, site, tier, lang, g = src
    rep = {"source": name, "site": site, "checked": True, "method": "", "read": [], "items": 0}
    st = state["sites"].setdefault(site, {})
    min_date = (now - timedelta(days=MAX_AGE_DAYS)).strftime("%Y-%m-%d") if MAX_AGE_DAYS else COVERAGE_START
    today = now.strftime("%Y-%m-%d")
    items = []
    try:
        fresh = st.get("discovered") and (now - datetime.fromisoformat(st["discovered"])) < timedelta(hours=REDISCOVER_HOURS)
        if st.get("cfg_pages") != NEWS_PAGES.get(site, []):
            fresh = False
            st["cfg_pages"] = NEWS_PAGES.get(site, [])
        if not fresh:
            starts = NEWS_PAGES.get(site, []) + [home_url(site)]
            feed, pages, errors = None, [], []
            for u in starts:
                try:
                    final, page = get_html(u)
                except Exception as e:
                    errors.append(f"{u}: {str(e)[:80]}"); continue
                feed = feed or find_feed(final, page)
                pages.append(final)
                if u == starts[-1] and site not in NEWS_PAGES:
                    pages += news_sections(final, page)
                if feed:
                    break
            if not feed and not pages:
                h = home_url(site)
                alt = h.replace("https://www.", "https://", 1) if "://www." in h else h.replace("https://", "https://www.", 1)
                try:
                    final, page = get_html(alt)
                    feed = find_feed(final, page)
                    pages = [final] + news_sections(final, page)
                except Exception as e:
                    errors.append(f"{alt}: {str(e)[:80]}")
            if not feed and not pages:
                for cand in ("feed/", "rss", "rss.xml"):
                    u = urljoin(home_url(site), cand)
                    if is_feed(u):
                        feed = u; break
            if not feed and not pages:
                raise OSError("site could not be opened: " + "; ".join(errors)[:200])
            st.update(feed=feed, pages=list(dict.fromkeys(pages))[:3], discovered=now.isoformat(timespec="seconds"))
        if st.get("feed"):
            rep["method"] = "site RSS/Atom feed"
            rep["read"].append(st["feed"])
            got, dropped = fetch(name, st["feed"], False, lang == "pl", min_date)
            for x in got:
                x["tier"] = tier
                x["links"][0]["type"] = "official" if tier == "official" else "press"
                x["detected"] = "site-feed"
            items += got
        else:
            rep["method"] = "news page"
            for page_url in st.get("pages", []):
                rep["read"].append(page_url)
                try:
                    final, page = get_html(page_url)
                except Exception as e:
                    rep.setdefault("page_errors", []).append(f"{page_url}: {str(e)[:80]}")
                    continue
                links = article_links(final, page)
                pw = state["pages"].get(page_url)
                first = pw is None
                seen = set(pw["seen"]) if pw else set()
                for u, t in links:
                    if u in seen:
                        continue
                    d = url_date(u)
                    if first and not (d and d >= min_date):
                        continue
                    if d and not year_allowed(d):  # v13.2
                        continue
                    if not keep_headline(t, lang):
                        continue
                    t_lang = "en" if (lang == "pl" and ("/en/" in u or "/en-" in u or (not re.search(r"[ąćęłńóśźż]", t, re.I)
                                       and re.search(r"\b(the|and|for|with|of)\b", t, re.I)))) else lang
                    items.append({"id": "live-" + hashlib.md5(canon(u).encode()).hexdigest()[:10],
                                  "date": d if d and d <= today else today, "title": t, "summary": "",
                                  "links": [{"label": f"{name} — article", "url": u,
                                             "type": "official" if tier == "official" else "press"}],
                                  "source_url": page_url, "tier": tier,
                                  "cos": [k for k, rx in COS.items() if re.search(rx, t, re.I)] or ["ALL"],
                                  "publisher": name, "lang": t_lang, "region": "National", "detected": "news-page"})
                state["pages"][page_url] = {"seen": ([u for u, _ in links] + [x for x in (pw["seen"] if pw else [])
                                            if x not in {u for u, _ in links}])[:600]}
                rep["links_on_page"] = rep.get("links_on_page", 0) + len(links)
                if first:
                    rep["note"] = "first visit - links remembered; undated old links are not added"
            if st.get("pages") and not rep.get("links_on_page") and not rep.get("page_errors"):
                rep["note"] = "pages gave no article links (they may need JavaScript) - Google News safety net covers it"
            if rep.get("page_errors") and not rep.get("links_on_page"):
                st.pop("discovered", None)
                raise OSError("; ".join(rep["page_errors"])[:200])
        rep.update(status="ok", items=len(items))
    except Exception as e:
        rep.update(status="error", error=str(e)[:200], items=0)
    return items, rep


def read_all_sites(state, now):
    rss_hosts = {host(u) for u in FEEDS.values()}
    sites, seen_sites = [], set()
    for src in SOURCES:
        name, site, tier, lang, g = src
        if g in ("fallback", "extra-id") or site in seen_sites:
            continue
        if g == "rss" and host("https://" + site) in rss_hosts or name in FEEDS:
            continue
        seen_sites.add(site)
        sites.append(src)
    items, reports, t0 = [], [], time.time()
    with ThreadPoolExecutor(max_workers=WORKERS) as ex:
        futs = {}
        for src in sites:
            futs[ex.submit(lambda s=src: read_site(s, state, now) if time.time() - t0 < DIRECT_BUDGET
                           else ([], {"source": s[0], "site": s[1], "checked": False, "status": "skipped",
                                      "error": "time budget reached", "items": 0}))] = src
        for f in as_completed(futs):
            got, rep = f.result()
            items += got
            reports.append(rep)
            tag = "OK " if rep.get("status") == "ok" else "SKIP"
            print(f"{tag} Site · {rep['source']} ({rep.get('method') or '-'}): {rep.get('items', 0)} items"
                  + (f" - {rep.get('error') or rep.get('note')}" if rep.get('error') or rep.get('note') else ""))
    reports.sort(key=lambda r: r["source"].lower())
    return items, reports


def extra_report(status, sigs):
    by_src = {}
    for r in status.get("rss", []) + status.get("websites", []) + status.get("extra_google_news", []):
        by_src.setdefault(r["source"], []).append(r)
    in_feed = {}
    for s in sigs:
        in_feed[s.get("publisher")] = in_feed.get(s.get("publisher"), 0) + 1
    rows = []
    for s in EXTRA:
        doms = set(s.get("domains") or [])
        recs = by_src.get(s["name"], []) + [r for r in status.get("websites", [])
                                             if r.get("site") in doms and r["source"] != s["name"]]
        rows.append({
            "source": s["name"], "id": s.get("id"), "tier": s.get("tier"), "lang": s.get("lang"),
            "checked_this_run": bool(recs),
            "methods": sorted({r.get("method", "") for r in recs}),
            "ok": sum(1 for r in recs if r.get("status") == "ok"), "failed": sum(1 for r in recs if r.get("status") != "ok"),
            "errors": [r.get("error") for r in recs if r.get("error")][:3],
            "items_found_this_run": sum(r.get("items", 0) for r in recs),
            "items_in_feed_under_this_name": in_feed.get(s["name"], 0),
            "note": EXTRA_SKIP.get(s["name"], ""),
        })
    return {"live_sources": len(EXTRA), "checked_this_run": sum(1 for r in rows if r["checked_this_run"]),
            "with_at_least_one_ok_read": sum(1 for r in rows if r["ok"]),
            "not_fetched": [{"source": k, "reason": v} for k, v in EXTRA_SKIP.items()],
            "reference_only": [s["name"] for s in EXTRA_REF], "sources": rows}


# ── E. HISTORY: month-by-month Google News searches for HISTORY_YEARS only ──
HISTORY_QUERIES = [
    # A. Policy & market design
    ("pl", '("rynek mocy" OR "aukcja mocy" OR "Prawo energetyczne" OR "ustawa o OZE" OR "ustawa wiatrakowa" OR "ustawa offshore")'),
    ("pl", '(URE OR taryfa OR "ceny energii" OR "zamrożenie cen" OR "bon energetyczny") (prąd OR energia)'),
    ("en", 'Poland ("capacity market" OR "energy law" OR "RES Act" OR "wind law" OR tariff OR "price freeze" OR "energy regulator")'),
    # B. Thermal generation & nuclear (incl. gas / LNG)
    ("pl", '(elektrownia OR "blok gazowo-parowy" OR kogeneracja OR elektrociepłownia OR "wygaszanie bloków") (Polska OR Polsce)'),
    ("pl", '("elektrownia jądrowa" OR SMR OR "Polskie Elektrownie Jądrowe" OR "małe reaktory")'),
    ("en", 'Poland ("power plant" OR CCGT OR "coal plant" OR lignite OR nuclear OR SMR OR LNG OR "Baltic Pipe")'),
    # C. Storage & renewables
    ("pl", '("magazyn energii" OR "magazyny energii" OR fotowoltaika OR "farma wiatrowa" OR "morska farma wiatrowa" OR biometan) (Polska OR Polsce)'),
    ("en", 'Poland ("battery storage" OR BESS OR "offshore wind" OR "onshore wind" OR "solar farm" OR PPA OR hydrogen)'),
    # D. Company & transaction signals
    ("pl", '(PGE OR Tauron OR Enea OR Energa OR Orlen OR PGNiG OR "ZE PAK" OR Polenergia) (inwestycja OR przejęcie OR umowa OR przetarg OR strategia OR finansowanie)'),
    ("en", 'Poland (PGE OR Tauron OR Enea OR Energa OR Orlen OR PGNiG OR Polenergia) (acquisition OR financing OR contract OR strategy OR stake)'),
    # E. Infrastructure & system development
    ("pl", '("przyłączenie do sieci" OR "sieć przesyłowa" OR "sieć dystrybucyjna" OR PSE OR "Gaz-System" OR ciepłownictwo) (energia OR prąd OR gaz)'),
    ("en", 'Poland (grid OR transmission OR interconnector OR "district heating" OR "grid connection")'),
    # F. Demand & flexibility
    ("pl", '("centra danych" OR "liczniki zdalnego odczytu" OR elektromobilność OR "stacje ładowania" OR elastyczność OR prosument) energia'),
    ("en", 'Poland ("data centre" OR "data center" OR "smart meter" OR "electric vehicle" OR "demand response" OR prosumer) energy'),
    # G. Competitiveness & just transition
    ("pl", '(górnictwo OR kopalnia OR "sprawiedliwa transformacja" OR PGG OR Bogdanka OR "ubóstwo energetyczne")'),
    ("en", 'Poland ("just transition" OR "coal mining" OR miners OR "energy-intensive" OR "energy poverty")'),
    # H. Market data & system operations
    ("pl", '(PSE OR TGE) ("ceny energii" OR rekord OR "okres przywołania" OR awaria OR "ujemne ceny" OR import)'),
    ("en", 'Poland ("electricity prices" OR "power prices" OR blackout OR "record demand" OR "negative prices" OR sabotage) grid'),
    # I. Adjacent sectors affecting power
    ("pl", '(wodór OR "pompy ciepła" OR LNG OR "rynek gazu" OR Azoty OR KGHM) energia (Polska OR Polsce)'),
    ("en", 'Poland (hydrogen OR "heat pumps" OR "gas market" OR LNG OR "green bonds") energy'),
]
BACKFILL_QUERIES = HISTORY_QUERIES
BACKFILL_WINDOWS = int(os.environ.get("PPP_BACKFILL_WINDOWS") or ("36" if MODE == "history" else "6"))
HISTORY_REV = "v13.4-all-years"  # v13.2: changing this restarts the history once


def history_months(today):
    """v13.2: (first day, first day of next month) for every month of HISTORY_YEARS, up to today."""
    out = []
    for y in HISTORY_YEARS:
        for m in range(1, 13):
            a = date(y, m, 1)
            if a > today:
                return out
            out.append((a, date(y + 1, 1, 1) if m == 12 else date(y, m + 1, 1)))
    return out


def gn_search(q, lang, extra):
    loc = "hl=pl&gl=PL&ceid=PL:pl" if lang == "pl" else "hl=en-GB&gl=GB&ceid=GB:en"
    return "https://news.google.com/rss/search?q=" + quote(f"{q} {extra}") + "&" + loc


def backfill(state, now, take):
    """v13.2: collects HISTORY_YEARS (default 2020 and 2021) one month at a time; runs FIRST with its own time budget."""
    t0 = time.time()
    bf = state.setdefault("backfill", {})
    months = history_months(now.date())
    sig = hashlib.md5(json.dumps([HISTORY_REV, HISTORY_YEARS, HISTORY_QUERIES]).encode()).hexdigest()[:10]
    if bf.get("sig") != sig:
        bf.clear()
        bf.update(sig=sig, next=months[0][0].isoformat() if months else "", done=not months, months={})
    bf.setdefault("months", {})
    rep = {"method": "Google News history (month by month)", "mode": MODE, "years": HISTORY_YEARS,
           "skipped_years": sorted(SKIP_YEARS), "next_month": bf.get("next"), "complete": bf.get("done", False),
           "windows_this_run": 0, "items": 0}
    if bf.get("done") or BACKFILL_WINDOWS <= 0:
        return rep
    pending = [(a, b) for a, b in months if a.isoformat() >= bf["next"]]
    for a, b in pending:
        if rep["windows_this_run"] >= BACKFILL_WINDOWS or time.time() - t0 > HISTORY_BUDGET - 45:
            break
        got, filtered, errors = 0, 0, 0
        for lang, q in HISTORY_QUERIES:
            url = gn_search(q, lang, f"after:{a.isoformat()} before:{b.isoformat()}")
            try:
                items, d = fetch(f"History · {a:%Y-%m}", url, True, False, COVERAGE_START, (lang, "general"))
                items = [x for x in items if a.isoformat() <= x["date"] < b.isoformat()]
                for x in items:
                    x["detected"] = "history"
                take(items); got += len(items); filtered += d
            except Exception as e:
                errors += 1
                print(f" SKIP history {a:%Y-%m} [{lang}] {q[:40]}: {str(e)[:100]}")
            time.sleep(0.8)
        if errors == len(HISTORY_QUERIES):
            print(f"FAIL History {a:%Y-%m}: all searches failed - will retry next run")
            break
        bf["months"][f"{a:%Y-%m}"] = {"items": got, "filtered_out": filtered, "failed_searches": errors}
        print(f"OK History {a:%Y-%m}: {got} items kept · {filtered} filtered out (not Poland / out of scope)")
        rep["windows_this_run"] += 1; rep["items"] += got
        bf["next"] = b.isoformat()
    if not [m for m in months if m[0].isoformat() >= bf["next"]]:
        bf["done"] = True
    rep.update(next_month=bf.get("next"), complete=bf.get("done", False),
               months_collected=len(bf["months"]), months_total=len(months),
               minutes=round((time.time() - t0) / 60, 1))
    return rep


# ── F. EXPANDED-SCOPE SEARCHES FOR NEW NEWS (last 7 days, every live run) ──
def scope_searches(take, status):
    recs = []
    for lang, q in HISTORY_QUERIES:
        rec = {"source": f"Scope search [{lang}] {q[:50]}", "checked": True, "method": "expanded-scope search (7 days)"}
        if time.time() - RUN_T0 > RUN_BUDGET:
            rec.update(status="skipped", error="time budget reached", items=0); recs.append(rec); continue
        try:
            items, d = fetch("Scope search", gn_search(q, lang, "when:7d"), True, False, COVERAGE_START, (lang, "general"))
            take(items)
            rec.update(status="ok", items=len(items), out_of_scope=d)
        except Exception as e:
            rec.update(status="error", error=str(e)[:200], items=0)
        recs.append(rec)
        time.sleep(0.6)
    ok = sum(1 for r in recs if r.get("status") == "ok")
    print(f"OK Expanded-scope searches: {ok}/{len(recs)} ran · {sum(r.get('items', 0) for r in recs)} items")
    status["scope_searches"] = recs


def year_round_robin(items):
    """v13.2: newest item of each year first, then the next of each year, ... (2020-2021 are not left to the end)."""
    by_year = {}
    for s in sorted(items, key=lambda s: s.get("date", ""), reverse=True):
        by_year.setdefault(s.get("date", "")[:4], []).append(s)
    out, queues = [], [q for _, q in sorted(by_year.items(), reverse=True)]
    while queues:
        for q in queues:
            out.append(q.pop(0))
        queues = [q for q in queues if q]
    return out


def translate_pending(store):
    """Polish items without a verified translation are translated here (end of every run, own time budget)."""
    if not translator_name():
        print("WARN No translation provider available - Polish items stay hidden until one works")
        return 0
    t0 = time.time()
    deadline = min(t0 + TRANSLATE_BUDGET, RUN_T0 + STEP_LIMIT - 180)
    TRN.set_deadline(deadline)
    todo = [s for s in store.values() if s.get("lang") == "pl" and not s.get("translated")
            and year_allowed(s.get("date", ""))]
    todo = year_round_robin(todo)[:TRANSLATE_PER_RUN]  # v13.2: every year gets its turn
    done = 0
    for i in range(0, len(todo), 40):
        if time.time() > deadline:
            break
        chunk = todo[i:i + 40]
        heads = translate([x["title"] for x in chunk])
        if not heads:
            break
        for x, h in zip(chunk, heads):
            if not h:
                continue
            x["title_pl"], x["title"], x["translated"] = x["title"], h, True
            x.pop("tr_pending", None)
            if not x.get("change_src"):
                x["change"] = change_line(x["title"], x.get("summary", ""))
            done += 1
    left = sum(1 for s in store.values() if s.get("lang") == "pl" and not s.get("translated") and year_allowed(s.get("date", "")))
    print(f"OK Translated {done} waiting Polish items ({translator_name()}) · {left} still waiting · stats {TRN.stats()}")
    return done


def trim_by_year(items):
    """v13.2: keeps up to MAX_PER_YEAR items per year (newest first within a year), MAX_ITEMS in total,
       so the oldest years are never cut off by the overall limit."""
    per_year, kept = {}, []
    for s in sorted(items, key=lambda s: (s["date"], s["id"]), reverse=True):
        y = s["date"][:4]
        if not MAX_PER_YEAR or per_year.get(y, 0) < MAX_PER_YEAR:
            per_year[y] = per_year.get(y, 0) + 1
            kept.append(s)
    if MAX_ITEMS and len(kept) > MAX_ITEMS:  # still too many: drop the newest-year surplus last, keep every year represented
        kept = year_round_robin(kept)[:MAX_ITEMS]
        kept.sort(key=lambda s: (s["date"], s["id"]), reverse=True)
    return kept


def main():
    now = datetime.now(timezone.utc)
    load_extra()
    old = {}
    if OUT.exists():
        try:
            old = {s["id"]: s for s in json.loads(OUT.read_text(encoding="utf-8")).get("signals", [])}
        except Exception:
            old = {}
    try:
        state = json.loads(WATCH.read_text(encoding="utf-8")) if WATCH.exists() else {}
    except Exception:
        state = {}
    state.setdefault("sites", {}); state.setdefault("pages", {})
    store, found = dict(old), {}
    status = {"rss": [], "websites": [], "google_news": []}
    print(f"Fetcher {FETCHER_VERSION} · mode: {MODE} · history years: {HISTORY_YEARS} · skipped years: {sorted(SKIP_YEARS)}")
    TRN.set_deadline(RUN_T0 + RUN_BUDGET + 120)
    print(f"Fetcher {FETCHER_VERSION} · translation:", translator_name() or "NONE AVAILABLE")

    def take(items, translate_now=True):
        for s in items:
            if not year_allowed(s.get("date")):  # v13.2
                continue
            s = add_translation(s, old, translate_now)
            store[s["id"]] = keep_enrichment(s, old)
            found[s["publisher"]] = found.get(s["publisher"], 0) + 1

    # E. HISTORY FIRST (own time budget) - 2020 and 2021 only
    status["backfill"] = backfill(state, now, lambda items: take(items, False))
    b = status["backfill"]
    print(f"History: next month {b.get('next_month')} · complete {b.get('complete')} · {b.get('items')} items this run")
    if MODE == "history":
        print("History mode: live sources skipped in this run")

    # A. known RSS feeds
    for name, url in (FEEDS.items() if MODE != "history" else []):
        rec = {"source": name, "checked": True, "method": "known RSS feed", "read": [url]}
        try:
            items, dropped = fetch(name, url, False, name in POLISH_FEEDS)
            take(items)
            rec.update(status="ok", items=len(items), out_of_scope=dropped)
            print(f"OK RSS · {name}: {len(items)} items ({dropped} out of scope)")
        except Exception as e:
            rec.update(status="error", error=str(e)[:200], items=0)
            print(f"SKIP RSS · {name}: {e}")
        status["rss"].append(rec)

    # B. every other website, read directly
    if MODE != "history":
        site_items, status["websites"] = read_all_sites(state, now)
        take(site_items)
        scope_searches(take, status)

    # D. Google News searches of the additional sources
    status["extra_google_news"] = []
    gn_min = (now - timedelta(days=EXTRA_GN_DAYS + 1)).strftime("%Y-%m-%d")

    def run_gn(job):
        name, url, lang, any_pub, tier = job
        rec = {"source": name, "checked": True, "method": "Google News search (additional source)", "read": [url]}
        if time.time() - RUN_T0 > RUN_BUDGET:
            rec.update(status="skipped", error="time budget reached", items=0)
            return [], rec
        time.sleep(0.5)
        try:
            items, dropped = fetch(f"Google News · {name}", gn_window(url, EXTRA_GN_DAYS), True, False, gn_min,
                                   (lang, tier) if any_pub else None)
            rec.update(status="ok", items=len(items), out_of_scope=dropped)
            return items, rec
        except Exception as e:
            rec.update(status="error", error=str(e)[:200], items=0)
            return [], rec

    with ThreadPoolExecutor(max_workers=EXTRA_GN_WORKERS) as ex:
        for items, rec in ex.map(run_gn, EXTRA_GN if MODE != "history" else []):
            new = [x for x in items if x["id"] not in store]
            take(items)
            rec["new_items"] = len(new)
            status["extra_google_news"].append(rec)
            print(("OK " if rec["status"] == "ok" else "SKIP ") + f"Google News · {rec['source']}: {rec.get('items', 0)} items"
                  + (f" - {rec.get('error')}" if rec.get("error") else ""))

    # C. Google News safety net
    if USE_GOOGLE_NEWS and MODE != "history":
        for g, url in build_groups().items():
            rec = {"source": g, "checked": True, "method": "Google News safety net"}
            if time.time() - RUN_T0 > RUN_BUDGET + 90:
                rec.update(status="skipped", error="time budget reached", items=0)
                status["google_news"].append(rec); continue
            try:
                items, dropped = fetch(f"Google News · {g}", url, True, False)
                new = [x for x in items if x["id"] not in store]
                take(items)
                rec.update(status="ok", items=len(items), only_found_here=len(new))
                print(f"OK Google News · {g}: {len(items)} items, {len(new)} not already found directly")
            except Exception as e:
                rec.update(status="error", error=str(e)[:200], items=0)
                print(f"SKIP Google News · {g}: {e}")
            status["google_news"].append(rec)
            time.sleep(1)

    translate_pending(store)

    excluded = set()
    try:
        excluded = set((json.loads(EXCLUDED_FILE.read_text(encoding="utf-8")).get("_excluded") or {}).keys())
    except Exception:
        pass
    kept, skipped_year = [], 0
    for s in store.values():
        if s["id"] in excluded:
            continue
        if not year_allowed(s.get("date", "")):  # v13.2: 2022 / 2023 removed from the dashboard
            skipped_year += 1
            continue
        if s.get("scope_by") == "ai" and s.get("scope_status") == "keep":
            kept.append(s); continue
        v, why = SC.judge_item(s)
        if v == "drop":
            continue
        s["scope_status"], s["scope_by"], s["scope_why"] = v, "rule", why
        kept.append(s)
    for s in kept:
        if s.get("summary_method") not in ("article", "ai", "extract") and s.get("summary") and not s.get("summary_pl"):
            s["summary"] = tidy(s.get("summary", ""))
        if not s.get("change_src") and (not s.get("change") or s["change"].endswith("…")):
            s["change"] = change_line(s["title"], s["summary"])
    print(f"Scope clean-up: removed {len(store) - len(kept) - skipped_year} off-scope items · "
          f"{skipped_year} items from skipped years {sorted(SKIP_YEARS)}")
    before = len(kept)
    kept = dedupe(kept)
    print(f"Duplicate clean-up: merged {before - len(kept)} duplicate items")
    rephrased = sum(1 for s in kept if HL.apply(s))            # v13.4: rule-based headline until the AI step rewrites it
    print(f"Headlines: {rephrased} rephrased by rule · {sum(1 for s in kept if s.get('display_method') == 'ai')} by AI")
    for s in kept:
        s["cos_headline"] = headline_companies(s)
        if "priority" not in s or "scope_sections" not in s:
            s["priority"], s["scope_sections"] = scope_tags(s.get("title_pl") or s.get("title", ""), s.get("summary", ""))
        s.pop("_ord", None); s.pop("_ordd", None)
    names = sorted({n for n, *_ in SOURCES})
    sigs = trim_by_year(kept)  # v13.2: per-year limit instead of "newest 6,000"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def write(path, obj):
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    print(f"signals.json: {len(sigs)} items (limits: total {MAX_ITEMS or 'none'}, per year {MAX_PER_YEAR or 'none'})")
    write(OUT, {"updated": stamp, "fetcher": FETCHER_VERSION, "sources_monitored": len(names),
                "coverage_start": COVERAGE_START, "history_years": HISTORY_YEARS, "skipped_years": sorted(SKIP_YEARS),
                "signals": sigs})
    write(WATCH, state)
    web = status["websites"]
    new_ids = [s["id"] for s in sigs if s["id"] not in old]
    write(STATUS, {
        "run_started_utc": now.isoformat(timespec="seconds"), "run_finished_utc": stamp,
        "fetcher": FETCHER_VERSION,
        "translation": translator_name() or "OFF",
        "scope_filter": "v13 scope.py (Poland AND power-sector topic) + AI judge",
        "items_with_article_summary": sum(1 for s in sigs if s.get("summary_method") == "article"),
        "registry_sources": len(names),
        "websites_read_directly": len(web) + len(status["rss"]),
        "websites_ok": sum(1 for r in web + status["rss"] if r.get("status") == "ok"),
        "websites_failed": [r["source"] for r in web + status["rss"] if r.get("status") != "ok"],
        "read_by_site_feed": sum(1 for r in web if r.get("method") == "site RSS/Atom feed"),
        "read_by_news_page": sum(1 for r in web if r.get("method") == "news page"),
        "google_news_safety_net": "on" if USE_GOOGLE_NEWS else "off",
        "new_items_this_run": len(new_ids), "new_item_ids": new_ids[:50], "items_in_feed": len(sigs),
        "max_items": MAX_ITEMS, "max_per_year": MAX_PER_YEAR,
        "history_years": HISTORY_YEARS, "skipped_years": sorted(SKIP_YEARS),
        "polish_items_waiting_for_translation": sum(1 for s in sigs if s.get("lang") == "pl" and not s.get("translated")),
        "rss": status["rss"], "websites": web, "google_news": status["google_news"],
        "extra_google_news": status.get("extra_google_news", []),
        "coverage_start": COVERAGE_START, "backfill": status.get("backfill", {}),
        "mode": MODE, "scope_searches": status.get("scope_searches", []),
        "earliest_item": min((s["date"] for s in sigs), default=""),
        "items_by_year": {y: sum(1 for s in sigs if s["date"][:4] == y) for y in sorted({s["date"][:4] for s in sigs})},
        "not_monitored": [{"source": n, "reason": r} for n, r in NOT_MONITORED],
        "additional_sources": extra_report(status, sigs),
    })
    ok = sum(1 for r in web + status["rss"] if r.get("status") == "ok")
    print(f"Websites read directly: {ok}/{len(web) + len(status['rss'])} OK · {len(new_ids)} new items · {len(sigs)} in feed")
    print("Items by year:", {y: sum(1 for s in sigs if s["date"][:4] == y) for y in sorted({s["date"][:4] for s in sigs})})
    ex = extra_report(status, sigs)
    print(f"Additional sources: {ex['checked_this_run']}/{ex['live_sources']} checked · {ex['with_at_least_one_ok_read']} read OK")
    print(f"Run time: {int(time.time() - RUN_T0)} s")
    print(f"Wrote {OUT}, {STATUS}")


if __name__ == "__main__":
    import traceback
    try:
        main()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
