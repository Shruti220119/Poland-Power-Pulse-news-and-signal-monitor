"""Poland Power Pulse feed fetcher
v12.3 (18 Dec 2026): STRICT MONITORING SCOPE + FAST TRANSLATION
  - Scope: a headline is kept only if it is about the power sector (CORE) and is not CSR / sponsorship / sport /
    tourism / culture / salt mines / consumer advice / opinion & interviews / job ads / transport / non-power
    business (NOT_POWER). The test is re-applied to EVERY stored item on every run, so old off-scope items
    are removed from signals.json automatically.
  - Translation: Polish headlines and summaries are sent to the translator in batches (one request per
    ~3,500 characters instead of one per text), up to 3,000 items / 7 minutes per run.
Poland Power Pulse - live feed fetcher v12.2 (stdlib only, no pip installs).
v12.2 (18 Dec 2026): TRANSLATION THAT ALWAYS RUNS + SUMMARIES KEPT
  - Translation no longer depends on the Azure key alone: if AZURE_TRANSLATOR_KEY is missing or rejected, the
    free Google Translate web endpoint is used (switch off with PPP_FREE_TRANSLATE=off).
  - Waiting Polish items are translated at the END of every run (live and history) with their own time
    allowance; in history mode the old timing check skipped this step completely.
  - Article summaries written by enrich_signals.py v2 (summary_method = "article") and the resolved
    publisher link (article_url) are kept between runs and no longer cut to 60 words.
  - Time limits: history mode 15 min of searches + translation; live mode 4 min of history.
v12.1 (18 Dec 2026): REPAIRED COPY
  - Fixes damage from copy-pasting the file through chat: square brackets had been stripped from the
    NEWS_PAGES lists (SyntaxError - the script could not start, so feed_status.json was never written)
    and from four regular expressions (A_TAG, find_feed, URL_DATE), which broke direct website reading.
  - History items are no longer translated one by one during the month-by-month search (thousands of
    single translator calls could overrun the 22-minute step limit). They are translated in batches of
    20 by translate_pending() at the end of the same run (up to TRANSLATE_PER_RUN), the rest next run.
v12.0 (18 Dec 2026): HISTORY FROM 2020 THAT ACTUALLY RUNS + EXPANDED-SCOPE SEARCHES
  - Why 2020 news was missing: the month-by-month history search ran LAST in each run and stopped once the
    run had used 10 minutes - which the website reading already used - so it never collected a month.
  - Now the history search runs FIRST, with its own time budget (HISTORY_BUDGET), 6 months per run by default
    (2020 -> today fills in automatically within about a day of 30-minute runs).
  - History mode: PPP_MODE=history skips the live sources and only collects history (36 months per run by
    default, ~18 minutes). Started from "Run workflow" (mode = history).
  - History queries cover all expanded-scope sections A-I in Polish and English (HISTORY_QUERIES, 20 searches
    per month). Changing them restarts the history from Jan 2020 automatically.
  - Expanded-scope searches also run for the last 7 days on every live run (section F), so new
    data-centre, grid, demand, just-transition, market-operations and gas/LNG news is picked up.
  - Polish items that could not be translated are retried every run (up to TRANSLATE_PER_RUN).
  - Duplicate check is faster (word sets cached) so thousands of history items do not slow the run.
v11.2 (17 Dec 2026): items PARTLY about Poland are kept - a headline naming another country is accepted
  when the summary names Poland or a Polish entity (e.g. a multi-country deal that includes Polish assets).
v11.1 (17 Dec 2026): POLAND-ONLY GUARD
  - Every item must be about Poland. Polish-language items are no longer accepted automatically:
    a headline that names another country/region (Germany, Lithuania, Spain, USA ...) is dropped unless
    it also names Poland, a Polish place, asset or Polish energy company (is_poland()).
v11.0 (17 Dec 2026): EXPANDED MONITORING SCOPE + NEWS FROM 1 JAN 2020
  - Coverage starts 1 January 2020 (COVERAGE_START). The 30-day limit for newly found site feeds is removed.
  - Scope = sections A-K of MONITORING_SCOPE_expanded.docx. Data centres, gas/LNG, politics with a power
    link, court rulings, sabotage/cyber, market data, demand & flexibility and just transition are now IN.
  - "When in doubt, capture": each item gets "priority" (High/Medium/Low) and "scope_sections" (A-I).
  - Up to MAX_ITEMS (6,000) items are kept in signals.json instead of 600.
v10.3: whole run capped at ~12 minutes so it always finishes inside the 30-minute cycle.
v10.2: signals.json records "fetcher" so you can see in the repo which script last wrote it.
v10: the additional sources in config/additional_feed_sources.json are checked on every run together with
     the existing sources (their RSS feeds, news pages and own Google News searches).

Every run (the GitHub workflow runs it every 30 minutes) EVERY website in the source registry is read
DIRECTLY from the website itself:
  A. Direct RSS feeds - the known publisher feeds.
  B. Direct website reading - for every other source the script opens the website itself:
       1. if the site publishes an RSS/Atom feed (found automatically from the page, or /feed, /rss),
          the feed is read;
       2. otherwise its news / press / current-report page is read and every NEW headline link is
          picked up (links already seen are remembered in data/site_watch.json).
  C. Google News "site:" searches - kept ONLY as a safety net for sites that block bots or need
     JavaScript. Set USE_GOOGLE_NEWS = False to switch it off.
data/feed_status.json records, for every source, how it was read in this run, whether it worked and
how many items it gave - the proof that every website was checked.

Guardrails
  1. Scope - headline must be inside the monitoring scope (IN_SCOPE / HARD_OFF / SOFT_OFF).
  2. Duplicates - the same event reported by several sources is stored ONCE (same_event()).
  3. Priority - kept version: 1 official - 2 free specialist - 3 free general -
                  4 subscription specialist - 5 subscription general, then earliest report.
  4. Coverage - the log and feed_status.json list every source and what it returned.
  5. Enrichment - fields written by scripts/enrich_signals.py are carried over between runs.
Optional translation of Polish items: GitHub secrets AZURE_TRANSLATOR_KEY / AZURE_TRANSLATOR_REGION."""
import json, os, re, time, hashlib, html, urllib.request, xml.etree.ElementTree as ET
from datetime import datetime, timezone, date
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, quote

OUT = Path(__file__).resolve().parent.parent / "data" / "signals.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) PolandPowerPulse/10.0 (news monitor)",   # v9
      "Accept": "text/html,application/xhtml+xml,application/rss+xml,application/atom+xml,application/xml;q=0.9,*/*;q=0.8",
      "Accept-Language": "pl,en;q=0.8"}
STATUS = OUT.parent / "feed_status.json"        # v9: per-run proof of what was checked
WATCH = OUT.parent / "site_watch.json"          # v9: discovered feeds/news pages + links already seen
USE_GOOGLE_NEWS = True                          # v9: safety net only - every site is read directly first
WORKERS = 16                                    # v10.3: websites read in parallel
TIMEOUT = 12                                    # v10.3: seconds per request
DIRECT_BUDGET = 6 * 60                          # v10.3: stop starting new sites after 6 minutes
MODE = (os.environ.get("PPP_MODE") or "live").strip().lower()                    # v12: "live" (default) or "history"
HISTORY_BUDGET = int(os.environ.get("PPP_HISTORY_MINUTES") or ("15" if MODE == "history" else "4")) * 60   # v12.2
RUN_BUDGET = (11 * 60) + (0 if MODE == "history" else HISTORY_BUDGET)              # v12: live searches keep their 11 min
TRANSLATE_PER_RUN = int(os.environ.get("PPP_TRANSLATE_PER_RUN") or "3000")          # v12: retry untranslated Polish items
TRANSLATE_BUDGET = int(os.environ.get("PPP_TRANSLATE_MINUTES") or "7") * 60          # v12.2: own time for translation
STEP_LIMIT = 28 * 60                                                                # v12.2: whole fetch step (workflow allows 25 min)
RUN_T0 = time.time()
COVERAGE_START = "2020-01-01"                   # v11: news is captured from this date
MAX_ITEMS = 6000                                # v11: items kept in signals.json (was 600)
MAX_AGE_DAYS = None                             # v11: no age limit for newly discovered feeds
REDISCOVER_HOURS = 24                           # v9: how often a site's feed / news page is looked up again

# v7: fields owned by enrich_signals.py. The fetcher rebuilds every item from the RSS each run,
# so without this list the enrichment was thrown away and had to be redone on every run.
ENRICH_KEYS = ("source_text", "change_src", "capacity_text", "capacity_src",
               "delay_text", "delay_src", "enriched_at", "history",
               "summary_method", "summary_src", "sum_tries", "article_url")       # v12.2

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

# ── SOURCE REGISTRY: every dashboard publisher → website, tier, language ────
# tier: official | specialist | general ; feed: "rss" (section A) or a Google News group (section B)
SOURCES = [
    # name, site (for site: search), tier, lang, group
    # Polish official — utilities, state bodies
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
    ("OSGE (ORLEN Synthos Green Energy)", "osge.com", "official", "pl", "pl-official2"),   # v10
    ("URE", "ure.gov.pl", "official", "pl", "pl-gov"),
    ("PSE", "pse.pl", "official", "pl", "pl-gov"),
    ("Ministry of Energy", "gov.pl/web/energia", "official", "pl", "pl-gov"),
    ("Ministry of Climate and Environment", "gov.pl/web/klimat", "official", "pl", "pl-gov"),
    ("Polish Government", "gov.pl/web/aktywa-panstwowe", "official", "pl", "pl-gov"),
    ("Chancellery of the Prime Minister (KPRM)", "gov.pl/web/premier", "official", "pl", "pl-gov"),
    ("Polish Government", "gov.pl", "official", "pl", "fallback"),   # Google News often gives only "gov.pl" as source
    # International official — companies, EU, lenders
    ("RWE", "rwe.com", "official", "en", "int-official"),
    ("Equinor", "equinor.com", "official", "en", "int-official"),
    ("Ørsted", "orsted.com", "official", "en", "int-official"),
    ("TotalEnergies", "totalenergies.com", "official", "en", "int-official"),
    ("EDP Renewables", "edp.com", "official", "en", "int-official"),   # also covers "EDP" items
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
    ("Better Energy", "betterenergy.com", "official", "en", "int-official3"),   # v10
    ("Enefit", "enefit.com", "official", "en", "int-official3"),               # v10
    ("Bankier.pl (ZE PAK ESPI report)", "bankier.pl", "general", "pl", "pl-press"),
    # Polish press / associations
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
    # International press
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
    # Law firms
    ("Dentons", "dentons.com", "general", "en", "int-law"),
    ("CMS", "cms.law", "general", "en", "int-law"),
    ("SSW", "ssw.solutions", "general", "en", "int-law"),
    # Direct-RSS publishers (section A) — listed so ranking and coverage use one registry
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
    # v9: sources listed in the dashboard's Sources panel that were not monitored before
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
    # v11: sources named in the expanded monitoring scope (section K)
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

# v9: listed in the Sources panel but not readable as a news website. Reported in feed_status.json.
NOT_MONITORED = [
    ("TED — EU tenders", "Procurement database - needs the TED Search API, not a news page"),
    ("e-Zamówienia / BZP", "Procurement database - needs its own API, not a news page"),
    ("Sejm API & ELI", "Legislative database - the Sejm news pages are read instead"),
]

# v9: news / press / current-report pages to read for a site. Sites not listed here start from their
# home page; the script then finds the feed or the news section by itself. If a page below moves or
# fails, the home page is used instead, so a wrong entry never stops a site from being read.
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
    "osge.com": ["https://osge.com/en/"],                    # v10
    "betterenergy.com": ["https://betterenergy.com/"],       # v10
    "enefit.com": ["https://www.enefit.com/en"],             # v10
}
NAV = re.compile(r"cookie|privacy|prywatno|polityka|regulamin|kontakt|contact|login|zaloguj|newsletter|kariera|career|"
                 r"sitemap|mapa strony|\brss\b|facebook|linkedin|twitter|youtube|instagram|deklaracja dost|accessibility", re.I)
PAID = {"Renewables Now", "PAP Biznes", "inspiratia", "Reuters", "MarketScreener", "Riviera", "NucNet",
        "Puls Biznesu", "Recharge", "Windpower Monthly", "Montel", "ICIS", "Bloomberg"}   # v11

# ── v10: ADDITIONAL SOURCES (config/additional_feed_sources.json) ───────────
EXTRA_CFG = Path(__file__).resolve().parent.parent / "config" / "additional_feed_sources.json"
EXTRA_GN_DAYS = 14                                # v10: Google News searches look back this many days
EXTRA_GN_WORKERS = 8                              # v10.3: Google News searches run 8 at a time
EXTRA = []                                        # v10: live sources from the config file
EXTRA_REF = []                                    # v10: reference-only sources (listed, not fetched)
EXTRA_GN = []                                     # v10: (source name, url, lang, accept_any, tier)
EXTRA_SKIP = {}                                   # v10: live sources with nothing readable → reason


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
            if d in have_sites:                       # already monitored under its existing name
                continue
            # first domain with news pages is read directly; the others only identify the publisher
            g = "extra" if (i == 0 and s.get("pages")) else "extra-id"
            SOURCES.append((name, d, tier, lang, g)); have_sites.add(d)
        if s.get("pages"):
            key = next((d for d in doms if any(host(p) == d.split("/")[0] or host(p).endswith("." + d.split("/")[0])
                                                 for p in s["pages"])), doms[0] if doms else None)
            if key:
                NEWS_PAGES[key] = list(dict.fromkeys(NEWS_PAGES.get(key, []) + s["pages"]))
                if key in have_sites and not any(x[1] == key and x[4] == "extra" for x in SOURCES):
                    # site was already in the registry under another group: make sure it is read directly
                    for j, x in enumerate(SOURCES):
                        if x[1] == key and x[4] in ("extra-id",):
                            SOURCES[j] = x[:4] + ("extra",)
        for u in s.get("rss", []):
            if host(u) not in feed_hosts:
                FEEDS[name] = u; feed_hosts.add(host(u))
                if lang == "pl":
                    POLISH_FEEDS.add(name)
        for u in s.get("google_news", []):
            accept_any = "site%3A" not in u and "site:" not in u   # keyword search → any publisher allowed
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


# ── B. GOOGLE NEWS GROUPS (one batched query per group, last 7 days) ────────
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
        if g in ("rss", "fallback") or g.startswith("extra"):   # v10: extra sources have their own searches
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


# v7: strip tracking parameters / fragments from article links (other parameters are kept,
# because some publishers use ?id= to identify the article, and Google News redirects need theirs)
TRACKING = re.compile(r"^(utm_.*|fbclid|gclid|mc_cid|mc_eid|igshid|ref|ref_src|cmpid|at_.*|wt_.*)$", re.I)


def clean_link(url):
    try:
        p = urlsplit((url or "").strip())
        q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING.match(k)]
        return urlunsplit((p.scheme, p.netloc, p.path, urlencode(q), ""))
    except Exception:
        return (url or "").strip()


# ── 1. SCOPE GUARDRAIL ──────────────────────────────────────────────────────
POLAND = re.compile(r"\bpoland\b|\bpolish\b|\bpolsk|\bpge\b|tauron|\benea\b|energa|orlen|ze pak|\bpse\b|\bure\b|baltica|bałtyk|baltyk|lubiatowo|warsaw|warszaw", re.I)
POWER = re.compile(r"power|energy|electric|grid|wind|solar|\bpv\b|batter|storage|bess|gas|ccgt|ocgt|nuclear|smr|coal|chp|heat|hydrogen|capacity|tariff|"
                   r"energ|prąd|elektrown|elektrociepł|wiatr|fotowolt|magazyn|jądrow|atomow|węgl|ciepł|ciepl|gazow|sieci|aukcj|rynek mocy|rynku mocy|taryf|\boze\b", re.I)
COS = {"PGE": r"\bpge\b", "ENEA": r"\benea\b", "ENERGA": r"energa", "ORLEN": r"orlen", "TAURON": r"tauron",
       "ZEPAK": r"ze pak", "PEJ": r"\bpej\b|polskie elektrownie j", "POLENERGIA": r"polenergia",
       "AXPO": r"\baxpo\b", "ENGIE": r"\bengie\b", "FORTUM": r"fortum", "EQUINOR": r"equinor",
       "ORSTED": r"ørsted|orsted", "RWE": r"\brwe\b", "TOTAL": r"totalenergies", "EDPR": r"\bedpr?\b",
       "IBERDROLA": r"iberdrola"}
INVESTORS = (r"pge|enea|energa|orlen|tauron|pej|pse|ure|ze pak|polenergia|synthos|osge|equinor|"
             r"ørsted|orsted|rwe|engie|axpo|fortum|edpr?|westinghouse|bechtel|ge vernova|"
             r"iberdrola|greenvolt|r\.power|dri|dtek|actis|northland|ocean winds|statkraft|qair|"
             r"enefit|cez|čez|eon|e\.on|vattenfall|totalenergies|baltic power|bałtyk|electrum|photon energy")
# v11: SCOPE = sections A-K of MONITORING_SCOPE_expanded.docx ("when in doubt, capture and tag Low")
IN_SCOPE = re.compile(
    r"energ|electric|power (plant|station|market|grid|sector|price|generation|purchase|demand|supply|system)|\bgrid\b|"
    r"\bwind\b|offshore|onshore|solar|\bpv\b|agri-?pv|photovolt|batter|storage|\bbess\b|pumped|hydro|geotherm|"
    r"nuclear|\bsmr\b|reactor|\bgas\b|\blng\b|\bfsru\b|baltic pipe|gaz-system|ccgt|ocgt|peaker|gas engine|\bcoal\b|lignite|"
    r"\bheat|\bchp\b|cogenerat|district heating|heat pump|hydrogen|electroly|biomethane|biogas|biomass|waste-to-energy|"
    r"capacity market|capacity auction|\bcfd\b|contract for difference|renewabl|\bppa\b|tariff|price cap|price freeze|"
    r"interconnect|transmission|substation|turbine|repower|transformer|curtail|blackout|redispatch|balancing|"
    r"\bets\b|\bco2\b|carbon price|\bcbam\b|emission allowance|necp|kpeik|pep ?2040|modernisation fund|just transition|"
    r"data cent(er|re)|smart meter|\bev\b|electric vehicle|charging|vehicle-to-grid|demand response|\bdsr\b|flexibilit|"
    r"prosumer|net-billing|energy communit|energy cluster|vulnerable consumer|energy poverty|mining region|\bmine\b|"
    r"cyber|sabotage|critical infrastructure|\bnabe\b|\bkse\b|\bure\b|\bpse\b|\btge\b|entso|\bacer\b|"
    r"prąd|elektrown|elektrociepł|wiatr|fotowolt|magazyn|jądrow|atomow|reaktor|węgl|wegl|kopalni|górnictw|gornictw|"
    r"ciepł|ciepl|kogenera|gazow|\bgaz(u|em|ie)?\b|wodór|wodor|biometan|biogaz|biomas|sieci|przesył|dystrybuc|"
    r"rynek mocy|rynku mocy|aukcj|kontrakt(y|ów)? różnicow|taryf|\boze\b|odnawialn|ceny energii|cen energii|"
    r"centr(um|a|ów|ach) danych|licznik|elektromobil|ładowar|ladowar|pompy? ciepła|prosument|klaster energi|"
    r"elastyczn|bilansow|blackout|cyberatak|ustaw\w* (o oze|offshore|wiatrakow)|prawo energetyczne|"
    r"\b(" + INVESTORS + r"|pgg|węglokoks|weglokoks|bogdanka|kghm|gaz-system|budimex|polimex|siemens energy|"
    r"vestas|nordex|siemens gamesa|sungrow|tesla|respect energy|columbus|ignitis|eneco|lightsource|ebrd|eib|bgk|pfr|nfośigw|nfosigw)\b", re.I)

HARD_OFF = re.compile(
    r"\bwwii\b|world war|second world war|nazi|holocaust|reparation|"
    r"\bhistory of\b|warsaw uprising|powstani[ae] warszawsk|\b19(39|44|45)\b|"
    r"football|\bsport|olympic|museum|exhibition|\bfilm\b|church|abortion|migra|refugee|"
    r"\bcrime\b|murder|police|"
    r"sponsor|konkurs|wolontariat|kariera|rekrutacj|stypendi|piknik|festiwal|maraton|"
    r"fuel price|petrol|diesel|ceny paliw|stacj[ae] paliw|benzyn|olej napędow|"
    r"gore street turns to spain and romania|to bring baltic offshore leaders to warsaw|cycle path", re.I)
SOFT_OFF = re.compile(
    r"\bnato\b|military|\barmy\b|apache|missile|fighter jet|\btanks?\b|security forum|ready to fight|"
    r"\bdefen[cs]e\b|wojsk|armi[ai]\b|zbrojeni|rakiet|"
    r"coalition partner|quits .*government|\belection\b|presidential (race|campaign)|political party|"
    r"\bpis\b|konfederacj|\blewica\b|\bpsl\b|polska 2050|wybor(y|ach|ów)\b|koalicj|"
    r"court rul|oil price|crude|ropa naftowa|ropy naftowej", re.I)
ENERGY_LINK = re.compile(
    r"energ|electric|power|prąd|grid|sieci|wind|wiatr|solar|fotowolt|batter|storage|magazyn|nuclear|jądrow|atom|"
    r"\bgas\b|gaz|\blng\b|coal|węgl|heat|ciepł|tariff|taryf|ure\b|pse\b|capacity|\bets\b|co2|data cent|centr\w* danych|"
    r"\b(" + INVESTORS + r")\b", re.I)

# v11.1: POLAND-ONLY GUARD
PL_MARK = re.compile(
    r"\bpoland|\bpolish\b|\bpolsk|\bpolsc|\bpolak|\bpl\b|"
    r"warsaw|warszaw|gdańsk|gdansk|gdyni|szczecin|świnouj|swinouj|krak|wrocław|wroclaw|łódź|lodz|łodz|poznań|poznan|"
    r"katowic|lublin|rzesz|białyst|bialyst|olsztyn|bydgosz|toruń|torun|kielc|opol|zielon\w* gór|gorzów|"
    r"śląsk|slask|silesi|pomorz|pomeran|mazow|masovi|wielkopol|małopol|malopol|podkarpac|lubus|kujaw|warmi|podlas|"
    r"bełchat|belchat|kozienic|połaniec|polaniec|ostrołęk|ostrolek|rybnik|jaworzn|dolna odra|dolnej odry|turów|turow|"
    r"pątnów|patnow|choczew|lubiatow|kopalin|żarnowiec|zarnowiec|łagisz|lagisz|siersza|stalowa wola|płock|plock|"
    r"bałtyk|baltyk|baltica|baltic power|baltyk|bc-wind|baltic east|"
    r"\b(pge|tauron|enea|energa|orlen|pgnig|ze pak|zepak|polenergia|\bpej\b|pse|ure|tge|gaz-system|psg|pgg|"
    r"bogdanka|węglokoks|kghm|azoty|synthos|nask|nfośigw|nfosigw|bgk|pfr|columbus|r\.power|electrum|respect energy|"
    r"photon energy polska|nabe)\b|sejm|senat|rp\b|rzeczpospolit|ministerstw|ministry of (climate|energy|state assets) (of poland)?", re.I)
FOREIGN = re.compile(
    r"\b(german\w*|niem(cy|iec|czech|iecki\w*)|czech\w*|czes\w*|czechach|lithuan\w*|litw\w*|litewsk\w*|ukrain\w*|"
    r"slovak\w*|słowac\w*|romani\w*|rumun\w*|spain|spanish|hiszpan\w*|portug\w*|swed\w*|szwec\w*|szwedz\w*|"
    r"denmark|danish|dani[ai]|duńsk\w*|norw\w*|norweg\w*|norwegi\w*|finland|finnish|finlandi\w*|fińsk\w*|"
    r"estoni\w*|eston\w*|latvi\w*|łotw\w*|łotews\w*|france|french|francj\w*|francus\w*|britain|british|\buk\b|"
    r"england|scotland|wielk\w* brytani\w*|brytyjs\w*|ireland|irish|irlandi\w*|netherlands|dutch|holandi\w*|"
    r"holenders\w*|belgi\w*|ital\w*|włosk\w*|włoch\w*|austri\w*|swiss|switzerland|szwajcar\w*|hungar\w*|węgier\w*|"
    r"węgrz\w*|bulgari\w*|bułgar\w*|greece|greek|grecj\w*|croati\w*|chorwac\w*|serbi\w*|slovenia\w*|"
    r"turkey|turkish|turcj\w*|tureck\w*|united states|\busa?\b|\bu\.s\.|america\w*|ameryk\w*|stan\w* zjednoczon\w*|"
    r"texas|california|canad\w*|kanad\w*|mexic\w*|brazil\w*|chile|china|chinese|chin(y|ach)|chińs\w*|japan\w*|japoni\w*|"
    r"korea\w*|koreańs\w*|india|indian|indi[ae]|indyjs\w*|australi\w*|vietnam\w*|taiwan\w*|africa\w*|afryk\w*|"
    r"saudi|qatar\w*|katar\w*|emirat\w*|israel\w*|izrael\w*|egypt\w*|morocc\w*|kazakh\w*|azerbaij\w*|georgia|"
    r"russia\w*|rosj\w*|rosyjs\w*|belarus\w*|białoru\w*|moldov\w*|mołdaw\w*|scandinavi\w*|skandynaw\w*|nordic|"
    r"balkan\w*|bałkan\w*|baltic states|państw\w* bałtyck\w*|kaliningrad\w*|królewc\w*|dubai)\b", re.I)


def is_poland(title, summary="", lang="en"):
    """v11.1: True only when the news is about Poland.
       - headline names Poland / a Polish place, asset, institution or company -> keep
       - headline names another country and nothing Polish -> keep only if the summary names Poland (v11.2)
       - Polish-language item with no foreign country in the headline -> keep
       - English item: the summary must name Poland or a Polish entity"""
    t = title or ""
    if PL_MARK.search(t):
        return True
    if FOREIGN.search(t):
        return bool(PL_MARK.search(summary or ""))   # v11.2: partly about Poland (summary names Poland) -> keep
    if lang == "pl":
        return True
    return bool(PL_MARK.search(summary or ""))


# ── v12.3 STRICT SCOPE (monitoring scope only) ──────────────────────────────
# An item is kept only when its headline is (1) about the power sector AND (2) about one of the
# monitoring-scope topics, and (3) is not CSR / sport / lifestyle / consumer advice / opinion / off-topic.
CORE = re.compile(
    r"electric|electricity|power (plant|station|market|grid|sector|price|generation|purchase|demand|supply|system|unit|project)|"
    r"\bgrid\b|\bwind\b|wind farm|offshore|onshore|solar|\bpv\b|photovolt|batter|storage|\bbess\b|pumped|hydropower|"
    r"nuclear|\bsmr\b|reactor|ccgt|ocgt|gas[- ]fired|gas turbine|\bcoal\b|lignite|\bchp\b|cogenerat|district heating|heat pump|"
    r"hydrogen|electroly|biomethane|biogas|biomass|capacity market|capacity auction|\bcfd\b|renewabl|\bppa\b|"
    r"energy (price|tariff|market|security|transition|storage|bill|sector|policy|company|group|law|act|regulat|mix|cluster|communit)|"
    r"interconnect|transmission|substation|turbine|repower|curtail|blackout|redispatch|balancing|\bets\b|\bco2\b|carbon|cbam|"
    r"necp|pep ?2040|utilit|\blng\b|\bfsru\b|baltic pipe|gas (market|price|supply|import|grid|pipeline)|data cent|smart meter|"
    r"prosumer|net-billing|\bmine\b|mines\b|mining|energy|elektromobil|electromobil|charging|ładowar|rynk\w* (energii|gazu|mocy)|\bmoc\w* zainstal|produkcj\w* energii|"
    r"prąd|energi[ai] elektryczn|elektrown|elektrociepł|ciepłown|cieplown|wiatr|farm\w* wiatrow|fotowolt|magazyn\w* energii|"
    r"jądrow|atomow|reaktor|węgl|wegl|kopal(ni|ń)|górnict|gornict|ciepł\w* systemow|kogenera|bloku? gazow|gazow|\bgaz(u|em|ie)?\b|"
    r"wodór|wodor|biometan|biogaz|biomas|sieci (elektro|energ|przesył|dystryb|ciepł|gaz)|przesył|dystrybuc|operator\w* system|"
    r"rynek mocy|rynku mocy|aukcj\w* (oze|mocy|offshore)|kontrakt\w* różnicow|taryf|\boze\b|odnawialn|cen\w* (energii|prądu|gazu|ciepła)|"
    r"\bdsr\b|wymian\w* licznik|centr\w* danych|licznik\w* (zdaln|inteligent)|prosument|net-billing|klaster\w* energ|spółdziel\w* energ|bilansow|"
    r"energetyk[aiętuo]\b|energetyczn|energii\b|turbin|\bgas\b|magazyn\w* (energii|ciepła)|nfoś|nfos|cyberat\w* .*(energ|tauron|pge|enea|orlen|pse)|infrastruktur\w* krytyczn|"
    r"tauron\w*|\benei\b|\benea\w*|\benerg(a|i|ą|ę|ę)\b|orlen\w*|lotos|"
    r"\benergi\w*|energetyc|ciepła\b|ciepło\b|ogrzewan|pomp\w* ciepła|uprawnie\w* do emisji|\bets\b|"
    r"\b(pge|tauron|enea|energa|orlen|pgnig|pse|ure|tge|gaz-system|ze pak|zepak|polenergia|pej|pgg|bogdanka|węglokoks|weglokoks|nabe|"
    r"baltic power|bałtyk|baltyk|baltica|osge|synthos green|qair|photon energy|r\.power|engie|fortum|equinor|ørsted|orsted|rwe|iberdrola|"
    r"edpr|axpo|statkraft|northland|ocean winds|electrum|greenvolt|eneris|polsat energi|westinghouse|gazprom)\b", re.I)

NOT_POWER = re.compile(   # CSR, sport, lifestyle, consumer advice, opinion, general business with no power angle
    r"sponsor|sponsoring|\bklub\w*|drużyn|druzyn|mecz\w*|\bliga\b|ligi\b|esport|e-sport|league of legends|\bmsi\b|siatk|piłk|pilk|"
    r"koszyk|hokej|żużel|zuzel|kibic|turnie|zawodnik|olimpi|mistrzost|\bsport|football|volleyball|basketball|"
    r"turyst|tourism|tourist|wakac|holiday|kultur|koncert|concert|teatr|muzeum|museum|wystaw|exhibition|film|serial|"
    r"dokument\w* (o|tv)|\bksiąż|book|"
    r"uczni|szkoł|szkol|school|student|dzieci|children|młodzież|mlodziez|youth|seniorz|charit|fundacj\w* (pge|tauron|enea|energa|orlen)|"
    r"wolontar|volunteer|darowizn|donat|konkurs|competition for|nagrod\w* (dla|w konkursie)|plebiscyt|ranking pracodaw|employer brand|"
    r"kobiet|women in|dzień (wiatru|ziemi|dziecka)|world wind day|piknik|festyn|festiwal|"
    r"jak wybrać|jak wybrac|poradnik|krok po kroku|czy warto|ile kosztuje|ile zapłacisz|how to choose|tips for|"
    r"opinion|op-ed|felieton|komentarz|wywiad|interview|podcast|webinar|"
    r"venture capital|\bvc/pe\b|fundusz\w* vc|kryptowalut|crypto|nieruchomoś|real estate|mieszkani|housing|"
    r"wielick|sol(i)? kamienn|salt mine|kopalni\w* soli|wypad\w* drogow|car crash|"
    r"na świecie|world'?s (largest|fastest|first)|"
    r"\bbal(e|u)?\b|bankiet|galeri|kopalnia sztuki|projekt mojego życia|powiśl|podprowadzaj|\brow\b|zawalił|pazern|"
    r"falownik|inwerter|\binverter|wprowadza (nowy|nową|nowe|do oferty)|blaupunkt|podwodn|horror|"
    r"horoskop|pogoda na|weather forecast|stadion|wisla plock|wisła płock|tauron liga|pge narodow|on loan|handball|piłkar|"
    r"media regionaln|pomysł na weekend|wieża ciśnień|talent|konsultant\w* snu|\bwstawać|energy drink|napoj|energetyki podbijają|"
    r"autobus|\bbus(es)?\b|pociąg|tramwaj|\bsamochod(?!\w* elektr)|\bcars?\b|toyota|hyundai|car of the year|ai clearing|biedronk|"
    r"zmarł|nie żyje|\bdied\b|obituar|renault|jaskini|ochry|piasku|kapitalocen|butl\w* z gaz|strona \d+ z \d+|arkusz zleceń|"
    r"instructor|\bjob\b|oferta pracy|opuszczon|abandoned|łapacz mgły|\bkin(o|ie)\b|\brap(er\w*|ow\w*|u|ie)?\b|dopalacz|sklep|tesla model|"
    r"airbus|samolot|aircraft|ghan|meksyk|mexic|"
    r"top ?10|historia kombinatu|ciemny dym|\bvc\b|startup|start-up|voice of poland|sanepid", re.I)

def in_scope(title, summary=""):
    """v12.3: strict monitoring-scope test on the headline (the summary is only used to rescue clear power items)."""
    t = title or ""
    if HARD_OFF.search(t) or NOT_POWER.search(t):
        return False
    if SOFT_OFF.search(t) and not ENERGY_LINK.search(t):
        return False
    if len(t.split()) < 3:                     # bare labels such as "Tauron" or "Innowacja | TAURON Wytwarzanie"
        return False
    return bool(CORE.search(t))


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


# ── 3. TRANSLATION (optional, Azure AI Translator) ──────────────────────────
TR_KEY, TR_REGION = os.environ.get("AZURE_TRANSLATOR_KEY", ""), os.environ.get("AZURE_TRANSLATOR_REGION", "")


FREE_TR = (os.environ.get("PPP_FREE_TRANSLATE") or "on").lower() not in ("off", "0", "no", "false")   # v12.2
_AZURE_OK = [bool(TR_KEY)]


def translator_name():
    return "Azure AI Translator" if _AZURE_OK[0] else ("free Google endpoint" if FREE_TR else "")


def _azure(texts):
    if not _AZURE_OK[0]:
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
        print(f"  AZURE TRANSLATE failed ({str(e)[:60]}) - using the free translator for the rest of this run")
        _AZURE_OK[0] = False
        return None


def _free_one(text):
    """v12.2: free Google Translate web endpoint (no key). Long text is sent in sentence chunks."""
    parts, cur = [], ""
    for sent in re.split(r"(?<=[.!?])\s+", text) or [text]:
        if cur and len(cur) + len(sent) > 1400:
            parts.append(cur); cur = sent
        else:
            cur = (cur + " " + sent).strip()
    if cur:
        parts.append(cur)
    out = []
    for chunk in parts:
        req = urllib.request.Request("https://translate.googleapis.com/translate_a/single?client=gtx&sl=pl&tl=en&dt=t&q="
                                     + quote(chunk), headers=UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read().decode("utf-8", errors="replace"))
        out.append("".join(seg[0] for seg in (data[0] or []) if seg and seg[0]))
        time.sleep(0.15)
    return " ".join(out).strip()


def _free_post(text):
    """v12.3: one POST call (no URL-length limit); retries on HTTP 429 / network errors."""
    body = urlencode({"q": text}).encode()
    for attempt in range(4):
        try:
            req = urllib.request.Request("https://translate.googleapis.com/translate_a/single?client=gtx&sl=pl&tl=en&dt=t",
                                         data=body, headers={**UA, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
            with urllib.request.urlopen(req, timeout=25) as r:
                data = json.loads(r.read().decode("utf-8", errors="replace"))
            return "".join(seg[0] for seg in (data[0] or []) if seg and seg[0])
        except Exception as e:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    return ""


def _free_batch(texts):
    """v12.3: many short texts in ONE request (joined by new lines) - ~20x faster than one call per text.
       Falls back to one call per text when the line count does not come back unchanged."""
    out = [""] * len(texts)
    idx = [i for i, t in enumerate(texts) if (t or "").strip() and t != "-"]
    i = 0
    while i < len(idx):
        group, size = [], 0
        while i < len(idx) and (not group or size + len(texts[idx[i]]) < 3500):
            group.append(idx[i]); size += len(texts[idx[i]]) + 1; i += 1
        clean_lines = [re.sub(r"\s+", " ", texts[k]).strip() for k in group]
        res = _free_post("\n".join(clean_lines)).split("\n")
        if len(res) == len(group):
            for k, r in zip(group, res):
                out[k] = r.strip()
        else:
            for k in group:
                out[k] = _free_one(texts[k])
        time.sleep(0.3)
    return out


def translate(texts):
    if not texts:
        return None
    res = _azure(texts)
    if res:
        return res
    if not FREE_TR:
        return None
    try:
        res = _free_batch(texts)
        return [r or (t if t == "-" else "") for r, t in zip(res, texts)]
    except Exception as e:
        print(f"  FREE TRANSLATE failed: {str(e)[:80]}")
        return None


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


def same_event(a, b):
    d = days(a, b)
    if d > 14:
        return ""
    if canon(a["links"][0]["url"]) == canon(b["links"][0]["url"]):
        return "R1 same article URL"
    wa, wb = words(a["title"]), words(b["title"])
    j, n = jacc(wa, wb)
    if j >= 0.6:
        return "R2 near-identical headline"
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
    # v7: if the dropped copy was already enriched but the kept one is not, keep the enrichment
    for k in ENRICH_KEYS:
        if k not in keep and k in drop:
            keep[k] = drop[k]
    return keep


def dedupe(items):
    out = []
    for s in sorted(items, key=lambda s: (s["date"], s["id"])):   # v7: id tie-break → identical order every run
        lo = len(out)                                             # v12: only items within 14 days can match
        while lo > 0 and days(out[lo - 1], s) <= 14:
            lo -= 1
        for i in range(lo, len(out)):
            o = out[i]
            rule = same_event(o, s)
            if rule:
                keep, drop = (s, o) if better(s, o) else (o, s)
                out[i] = merge(keep, drop)
                print(f"  DUPLICATE [{rule}] kept {keep['publisher']} · dropped {drop['publisher']}: {drop['title'][:70]}")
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
        return s[:10] if re.match(r"\d{4}-\d{2}-\d{2}", s) else None   # v9: ISO dates from Atom feeds


# ── FETCH ───────────────────────────────────────────────────────────────────
ATOM = "{http://www.w3.org/2005/Atom}"


def feed_entries(root):
    """v9: (title, link, description, date, element) for RSS <item> and Atom <entry>."""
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


def fetch(name, url, google=False, polish_feed=False, min_date=COVERAGE_START, accept_any=None):   # v10: accept_any=(lang, tier)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        root = ET.fromstring(r.read())
    out, dropped = [], 0
    for title, link, desc, date_raw, it in feed_entries(root):          # v9: RSS and Atom
        title = clean(title)
        link = clean_link(link)                                          # v7: tracking parameters removed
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
            if not reg and accept_any:                    # v10: keyword search of an additional source
                reg = (src_name or host(source_url) or name, "", "general", accept_any[0], "extra")
            if not reg:                                   # result from a site we do not monitor
                continue
            publisher, _, tier, lang, _ = reg
            desc = "" if desc.startswith(title) else desc
        else:
            reg = lookup(link)
            if reg:
                tier = reg[2]
        if not (title and link and date_) or date_ < min_date:
            continue
        hay = f"{title} {desc}"
        if not is_poland(title, desc, lang):              # v11.1: Poland-only guard (Polish sources included)
            dropped += 1
            print(f"  NOT-POLAND ({publisher}): {title[:90]}")
            continue
        if not (POWER.search(hay) or IN_SCOPE.search(title)):
            continue
        if not in_scope(title):
            dropped += 1
            print(f"  OUT-OF-SCOPE ({publisher}): {title[:90]}")
            continue
        cos = [k for k, rx in COS.items() if re.search(rx, hay, re.I)] or ["ALL"]
        item = {
            "id": "live-" + hashlib.md5(canon(link).encode()).hexdigest()[:10],
            "date": date_, "title": title,                # exact publisher headline (never rewritten)
            "summary": tidy(desc),
            "links": [{"label": f"{publisher} — article", "url": link,
                       "type": "official" if tier == "official" else "press"}],
            "source_url": source_url, "tier": tier,
            "cos": cos, "publisher": publisher, "lang": lang, "region": "National",
        }
        if is_paid(item):
            item["links"][0]["label"] += " · subscription required"
        item["priority"], item["scope_sections"] = scope_tags(title, item["summary"])   # v11
        out.append(item)
    return out, dropped


def add_translation(item, old, now=True):
    """now=False (v12.1, history items): no translator call here - translate_pending() does it in batches."""
    if item["lang"] != "pl":
        item["change"] = change_line(item["title"], item["summary"])
        return item
    prev = old.get(item["id"])
    if prev and prev.get("translated"):
        for k in ("title", "title_pl", "summary", "summary_pl", "change", "translated"):
            if k in prev:
                item[k] = prev[k]
        return item
    res = translate([item["title"], item["summary"]] if item["summary"] else [item["title"]]) if now else None
    if res:
        item["title_pl"], item["title"] = item["title"], res[0]   # Polish headline kept in title_pl
        if item["summary"]:
            item["summary_pl"], item["summary"] = item["summary"], res[1]
        item["translated"] = True
    item["change"] = change_line(item["title"], item["summary"])
    return item


def keep_enrichment(item, old):
    """v7: carry over everything enrich_signals.py wrote for this item on an earlier run."""
    prev = old.get(item["id"])
    if not prev:
        return item
    for k in ENRICH_KEYS:
        if k in prev:
            item[k] = prev[k]
    if prev.get("change_src") and prev.get("change"):       # article-based "what changed" wins over the RSS line
        item["change"] = prev["change"]
    if prev.get("summary_method") == "article":             # v12.2: article summary + translation survive the refresh
        for k in ("summary", "summary_pl", "title", "title_pl", "translated"):
            if k in prev:
                item[k] = prev[k]
    if prev.get("article_url") and item.get("links"):       # v12.2: publisher link instead of the Google redirect
        item["links"][0]["url"] = prev["article_url"]
    return item


def headline_companies(s):
    """v7: companies named in the HEADLINE only (dashboard v81+ uses this to tell policy news from company news)."""
    h = f'{s.get("title", "")} {s.get("title_pl", "")}'
    return [k for k, rx in COS.items() if re.search(rx, h, re.I)]


# ── B. DIRECT WEBSITE READING (v9) ─────────────────────────────────────────
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin
from datetime import timedelta

A_TAG = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", re.I | re.S)
LINK_TAG = re.compile(r"<link\b[^>]*>", re.I)
NEWS_SECTION = re.compile(r"aktualno|wiadomo|komunikat|news|press|media|prasa|prasow|newsroom|raporty bie|current report|"
                          r"espi|insights|publikacj|ogłoszeni|ogloszeni", re.I)
URL_DATE = re.compile(r"(20\d\d)[/\-](0[1-9]|1[0-2])(?:[/\-](0[1-9]|[12]\d|3[01]))?")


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
            m = re.search(r"href\s*=\s*[\"']([^\"']+)", tag, re.I)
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
        if len([x for x in path.split("/") if x]) < 2:            # home / section pages are not articles
            continue
        if not (25 <= len(text) <= 300) or NAV.search(text) or NAV.search(path):
            continue
        seen.add(full)
        out.append((full, text))
    return out


def news_sections(page_url, page, limit=2):
    """Links on the home page that lead to the news / press / current-report section."""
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
    return f"{y}-{mo}-{d}"


def home_url(site):
    h, _, path = site.partition("/")
    return f"https://{'www.' if h.count('.') == 1 and h not in ('r.power', 'act.is', 'ua.news', 'cms.law') else ''}{h}/{path}"


def keep_headline(t, lang):
    """Same relevance test the feeds use: about Poland, power-sector, in scope."""
    if not (is_poland(t, "", lang) and (POWER.search(t) or IN_SCOPE.search(t))):   # v11.1
        return False
    return in_scope(t)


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
        if st.get("cfg_pages") != NEWS_PAGES.get(site, []):     # v10: news pages changed in the config → look again now
            fresh = False
            st["cfg_pages"] = NEWS_PAGES.get(site, [])
        if not fresh:                                          # ── discovery (once a day) ──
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
                    pages += news_sections(final, page)       # find the news section from the home page
                if feed:
                    break
            if not feed and not pages:                         # www. / no-www. variant of the home page
                h = home_url(site)
                alt = h.replace("https://www.", "https://", 1) if "://www." in h else h.replace("https://", "https://www.", 1)
                try:
                    final, page = get_html(alt)
                    feed = find_feed(final, page)
                    pages = [final] + news_sections(final, page)
                except Exception as e:
                    errors.append(f"{alt}: {str(e)[:80]}")
            if not feed and not pages:
                for cand in ("feed/", "rss", "rss.xml"):        # last try: common feed addresses
                    u = urljoin(home_url(site), cand)
                    if is_feed(u):
                        feed = u; break
            if not feed and not pages:
                raise OSError("site could not be opened: " + "; ".join(errors)[:200])
            st.update(feed=feed, pages=list(dict.fromkeys(pages))[:3], discovered=now.isoformat(timespec="seconds"))
        if st.get("feed"):                                     # ── 1. the site's own feed ──
            rep["method"] = "site RSS/Atom feed"
            rep["read"].append(st["feed"])
            got, dropped = fetch(name, st["feed"], False, lang == "pl", min_date)
            for x in got:
                x["tier"] = tier
                x["links"][0]["type"] = "official" if tier == "official" else "press"
                x["detected"] = "site-feed"
            items += got
        else:                                                  # ── 2. the site's news page(s) ──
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
                    if first and not (d and d >= min_date):     # first visit: only links dated in the URL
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
                st.pop("discovered", None)                       # look the site up again next run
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
        if g in ("fallback", "extra-id") or site in seen_sites:   # v10
            continue
        if g == "rss" and host("https://" + site) in rss_hosts or name in FEEDS:
            continue                                           # read by its known RSS feed (A)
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
            tag = "OK  " if rep.get("status") == "ok" else "SKIP"
            print(f"{tag} Site · {rep['source']} ({rep.get('method') or '-'}): {rep.get('items', 0)} items"
                  + (f" - {rep.get('error') or rep.get('note')}" if rep.get('error') or rep.get('note') else ""))
    reports.sort(key=lambda r: r["source"].lower())
    return items, reports


def extra_report(status, sigs):
    """v10: one line per additional source - what was read this run, whether it worked, items in the feed."""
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
                                             if r.get("site") in doms and r["source"] != s["name"]]   # read under an existing name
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


# ── E. v12: HISTORY FROM 1 JAN 2020 (month-by-month Google News searches) ────
# Every query is tied to Poland and together they cover expanded-scope sections A-I. Edit freely:
# a change restarts the history from COVERAGE_START on the next run.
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
BACKFILL_QUERIES = HISTORY_QUERIES                    # name kept for older notes
BACKFILL_WINDOWS = int(os.environ.get("PPP_BACKFILL_WINDOWS") or ("36" if MODE == "history" else "6"))


def _month_windows(start, end):
    y, m = int(start[:4]), int(start[5:7])
    while True:
        a = date(y, m, 1)
        if a > end:
            return
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        yield a, date(ny, nm, 1)
        y, m = ny, nm


def gn_search(q, lang, extra):
    loc = "hl=pl&gl=PL&ceid=PL:pl" if lang == "pl" else "hl=en-GB&gl=GB&ceid=GB:en"
    return "https://news.google.com/rss/search?q=" + quote(f"{q} {extra}") + "&" + loc


def backfill(state, now, take):
    """v12: collects one calendar month at a time from COVERAGE_START; runs FIRST with its own time budget."""
    t0 = time.time()
    bf = state.setdefault("backfill", {})
    sig = hashlib.md5(json.dumps([COVERAGE_START, HISTORY_QUERIES]).encode()).hexdigest()[:10]
    if bf.get("sig") != sig:
        bf.clear(); bf.update(sig=sig, next=COVERAGE_START, done=False, months={})
    bf.setdefault("months", {})
    today = now.date()
    if bf.get("done") and bf.get("next", "") <= today.isoformat()[:7] + "-01":
        bf["done"] = False                              # a new month started since the history was completed
    rep = {"method": "Google News history (month by month)", "mode": MODE, "from": COVERAGE_START,
           "next_month": bf.get("next"), "complete": bf.get("done", False), "windows_this_run": 0, "items": 0}
    if bf.get("done") or BACKFILL_WINDOWS <= 0:
        return rep
    for a, b in _month_windows(bf["next"], today):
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
                print(f"  SKIP history {a:%Y-%m} [{lang}] {q[:40]}: {str(e)[:100]}")
            time.sleep(0.8)
        if errors == len(HISTORY_QUERIES):              # Google blocked every search: retry this month next run
            print(f"FAIL History {a:%Y-%m}: all searches failed - will retry next run")
            break
        bf["months"][f"{a:%Y-%m}"] = {"items": got, "filtered_out": filtered, "failed_searches": errors}
        print(f"OK   History {a:%Y-%m}: {got} items kept · {filtered} filtered out (not Poland / out of scope)")
        rep["windows_this_run"] += 1; rep["items"] += got
        bf["next"] = b.isoformat()
        if b > today:
            bf["done"] = True
            break
    rep.update(next_month=bf.get("next"), complete=bf.get("done", False),
               months_collected=len(bf["months"]), minutes=round((time.time() - t0) / 60, 1))
    return rep


# ── F. v12: EXPANDED-SCOPE SEARCHES FOR NEW NEWS (last 7 days, every live run) ──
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
    print(f"OK   Expanded-scope searches: {ok}/{len(recs)} ran · {sum(r.get('items', 0) for r in recs)} items")
    status["scope_searches"] = recs


def translate_pending(store):
    """v12.2: Polish items saved without a translation are translated here (end of every run, own time budget)."""
    if not translator_name():
        return 0
    t0 = time.time()
    deadline = min(t0 + TRANSLATE_BUDGET, RUN_T0 + STEP_LIMIT)
    todo = [s for s in store.values() if s.get("lang") == "pl" and not s.get("translated")]
    todo.sort(key=lambda s: s.get("date", ""), reverse=True)            # newest first
    todo = todo[:TRANSLATE_PER_RUN]
    done = 0
    for i in range(0, len(todo), 40):
        if time.time() > deadline:
            break
        chunk = todo[i:i + 40]
        heads = translate([x["title"] for x in chunk])
        if not heads:
            break
        sums = translate([x.get("summary") or "-" for x in chunk]) or [None] * len(chunk)
        for x, h, sm in zip(chunk, heads, sums):
            if not h:
                continue
            x["title_pl"], x["title"], x["translated"] = x["title"], h, True
            if sm and x.get("summary") and sm != "-":
                x["summary_pl"], x["summary"] = x["summary"], sm
            if not x.get("change_src"):
                x["change"] = change_line(x["title"], x.get("summary", ""))
            done += 1
    left = sum(1 for s in store.values() if s.get("lang") == "pl" and not s.get("translated"))
    print(f"OK   Translated {done} waiting Polish items ({translator_name()}) · {left} still waiting")
    return done


def main():
    now = datetime.now(timezone.utc)
    load_extra()                                               # v10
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
    print("Fetcher v12.3 · mode:", MODE)
    print("Fetcher v12.3 · translation:", translator_name() or "OFF (no AZURE_TRANSLATOR_KEY and PPP_FREE_TRANSLATE=off)")

    def take(items, translate_now=True):
        for s in items:
            s = add_translation(s, old, translate_now)
            store[s["id"]] = keep_enrichment(s, old)             # v7: enrichment survives the refresh
            found[s["publisher"]] = found.get(s["publisher"], 0) + 1

    # E. v12: HISTORY FIRST (own time budget) - month by month from 1 Jan 2020.
    #    v12.1: history items are translated afterwards in batches (translate_pending), not one by one.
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
            print(f"OK   RSS · {name}: {len(items)} items ({dropped} out of scope)")
        except Exception as e:
            rec.update(status="error", error=str(e)[:200], items=0)
            print(f"SKIP RSS · {name}: {e}")
        status["rss"].append(rec)

    # B. every other website, read directly
    if MODE != "history":
        site_items, status["websites"] = read_all_sites(state, now)
        take(site_items)
        scope_searches(take, status)                           # F. v12

    # D. v10: Google News searches of the additional sources (last EXTRA_GN_DAYS days)
    status["extra_google_news"] = []
    gn_min = (now - timedelta(days=EXTRA_GN_DAYS + 1)).strftime("%Y-%m-%d")

    def run_gn(job):
        name, url, lang, any_pub, tier = job
        rec = {"source": name, "checked": True, "method": "Google News search (additional source)", "read": [url]}
        if time.time() - RUN_T0 > RUN_BUDGET:                  # v10.3: never overrun the 30-minute cycle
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
            print(("OK   " if rec["status"] == "ok" else "SKIP ") + f"Google News · {rec['source']}: {rec.get('items', 0)} items"
                  + (f" - {rec.get('error')}" if rec.get("error") else ""))

    # C. Google News safety net
    if USE_GOOGLE_NEWS and MODE != "history":
        for g, url in build_groups().items():
            rec = {"source": g, "checked": True, "method": "Google News safety net"}
            if time.time() - RUN_T0 > RUN_BUDGET + 90:         # v10.3: skip the rest if the run is late
                rec.update(status="skipped", error="time budget reached", items=0)
                status["google_news"].append(rec); continue
            try:
                items, dropped = fetch(f"Google News · {g}", url, True, False)
                new = [x for x in items if x["id"] not in store]
                take(items)
                rec.update(status="ok", items=len(items), only_found_here=len(new))
                print(f"OK   Google News · {g}: {len(items)} items, {len(new)} not already found directly")
            except Exception as e:
                rec.update(status="error", error=str(e)[:200], items=0)
                print(f"SKIP Google News · {g}: {e}")
            status["google_news"].append(rec)
            time.sleep(1)                                      # be polite to Google News

    # v12.2: translate Polish items still waiting (history items + earlier failures) - every run, own time budget
    translate_pending(store)

    kept = [s for s in store.values() if in_scope(s.get("title_pl") or s.get("title", ""))
            and not (s.get("title_pl") and NOT_POWER.search(s.get("title", "")))      # v12.3: English headline too
            and is_poland(s.get("title_pl") or s.get("title", ""), s.get("summary", ""), s.get("lang", "en"))
            and (not s.get("title_pl") or is_poland(s.get("title", ""), s.get("summary", ""), "pl"))]   # v11.1
    for s in kept:
        if s.get("summary_method") != "article":                # v12.2: article summaries are kept whole
            s["summary"] = tidy(s.get("summary", "")) if s.get("summary") else ""
        if not s.get("change_src") and (not s.get("change") or s["change"].endswith("…")):   # v7: never touch an enriched line
            s["change"] = change_line(s["title"], s["summary"])
    print(f"Scope clean-up: removed {len(store) - len(kept)} off-scope items")
    before = len(kept)
    kept = dedupe(kept)
    print(f"Duplicate clean-up: merged {before - len(kept)} duplicate items")
    for s in kept:
        s["cos_headline"] = headline_companies(s)             # v7
        if "priority" not in s or "scope_sections" not in s:   # v11: tag items saved by older versions
            s["priority"], s["scope_sections"] = scope_tags(s.get("title_pl") or s.get("title", ""), s.get("summary", ""))
        s.pop("_ord", None); s.pop("_ordd", None)
    names = sorted({n for n, *_ in SOURCES})
    sigs = sorted(kept, key=lambda s: (s["date"], s["id"]), reverse=True)[:MAX_ITEMS]   # v11
    OUT.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def write(path, obj):                                      # v7: write-then-rename, never a half-written file
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    write(OUT, {"updated": stamp, "fetcher": "v12.3", "sources_monitored": len(names),
                "coverage_start": COVERAGE_START, "signals": sigs})
    write(WATCH, state)
    web = status["websites"]
    new_ids = [s["id"] for s in sigs if s["id"] not in old]
    write(STATUS, {
        "run_started_utc": now.isoformat(timespec="seconds"), "run_finished_utc": stamp,
        "translation": translator_name() or "OFF",
        "scope_filter": "v12.3 strict monitoring scope",
        "items_with_article_summary": sum(1 for s in sigs if s.get("summary_method") == "article"),
        "registry_sources": len(names),
        "websites_read_directly": len(web) + len(status["rss"]),
        "websites_ok": sum(1 for r in web + status["rss"] if r.get("status") == "ok"),
        "websites_failed": [r["source"] for r in web + status["rss"] if r.get("status") != "ok"],
        "read_by_site_feed": sum(1 for r in web if r.get("method") == "site RSS/Atom feed"),
        "read_by_news_page": sum(1 for r in web if r.get("method") == "news page"),
        "google_news_safety_net": "on" if USE_GOOGLE_NEWS else "off",
        "new_items_this_run": len(new_ids), "new_item_ids": new_ids[:50], "items_in_feed": len(sigs),
        "polish_items_waiting_for_translation": sum(1 for s in sigs if s.get("lang") == "pl" and not s.get("translated")),
        "rss": status["rss"], "websites": web, "google_news": status["google_news"],
        "extra_google_news": status.get("extra_google_news", []),                 # v10
        "coverage_start": COVERAGE_START, "backfill": status.get("backfill", {}),   # v11
        "mode": MODE, "scope_searches": status.get("scope_searches", []),          # v12
        "earliest_item": min((s["date"] for s in sigs), default=""),               # v12
        "items_by_year": {y: sum(1 for s in sigs if s["date"][:4] == y) for y in sorted({s["date"][:4] for s in sigs})},
        "not_monitored": [{"source": n, "reason": r} for n, r in NOT_MONITORED],
        "additional_sources": extra_report(status, sigs),                          # v10
    })
    ok = sum(1 for r in web + status["rss"] if r.get("status") == "ok")
    print(f"Websites read directly: {ok}/{len(web) + len(status['rss'])} OK · {len(new_ids)} new items · {len(sigs)} in feed")
    ex = extra_report(status, sigs)
    print(f"Additional sources: {ex['checked_this_run']}/{ex['live_sources']} checked · {ex['with_at_least_one_ok_read']} read OK")
    print(f"Run time: {int(time.time() - RUN_T0)} s")
    print(f"Wrote {OUT}, {STATUS}")


if __name__ == "__main__":
    import sys, traceback
    try:
        main()
    except Exception:                                          # v10.1: show the error clearly in the Actions log
        traceback.print_exc()
        sys.exit(1)
