"""Offline tests for the Poland Power Pulse pipeline (no network needed).
Run:  python -m unittest discover -s tests -v        (from the repository root)"""
import json, os, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import scope, translator, article_reader as ar, enrich_signals as en, ai_rewrite as ai


# ── 1. scope ────────────────────────────────────────────────────────────────
KEEP = [
    ("Tavion starts construction of Polish battery parks", "", "en"),
    ("Poland’s PGE signs deals for 1.2GW of new gas-fired capacity", "", "en"),
    ("Enea Elektrownia Połaniec zwiększyła moc dzięki modernizacji bloku nr 5", "", "pl"),
    ("Baltic Power: wiatraki wyższe od Pałacu Kultury. Wielka farma wiatrowa ORLENU", "", "pl"),
    ("Grid forming w magazynach energii. Wymagania PSE jeszcze w tym roku", "", "pl"),
    ("Polska firma dostarczy część rur Baltic Pipe", "", "pl"),
    ("Westinghouse launches Polish nuclear FEED work", "", "en"),
    ("Turbine supplier selected for Baltyk II and III projects in Poland", "", "en"),
    ("Jest autopoprawka rządu do ustawy wiatrakowej. Co się zmieniło?", "", "pl"),
    ("Poważny atak na Orlen. Tropy prowadzą na wschód", "", "pl"),
    ("Zofia Paryła na czele Energi. Wcześniej była prezesem Lotosu", "", "pl"),
    ("Referendum strajkowe w PGG. Związkowcy domagają się podwyżek", "", "pl"),
    ("Dentons advises Cero Generation on the sale of a Polish solar portfolio", "", "en"),
]
DROP = [
    ("Budimex na TRAKO 2025: Zielona energia, nowoczesny sprzęt i wsparcie dla kolei", "", "pl"),
    ("UOKiK bada przejęcie Orlen Paczki przez Pocztę Polską. Złożono wniosek", "", "pl"),
    ("Nuclear attack in Ukraine should spark ‘devastating’ Nato response, says Poland", "", "en"),
    ("Orlen Wisła Płock: Mirsad Terzic next two seasons", "", "en"),
    ("Poland: MAN to Supply 18 Electric Buses to Gdańsk", "", "en"),
    ("Jak podłączyć butlę z gazem?", "", "pl"),
    ("Energa i Klub Hokejowy Toruń razem w kolejnym sezonie", "", "pl"),
    ("Zamienią kopalnię w centrum technologii kosmicznych. Projekt wart 100 mld zł", "", "pl"),
    ("Germany approves new wind farm subsidies for 2027", "", "en"),                 # other country, no Poland
    ("Malaysia bets on data centres. The AI boom is held back by resources", "", "en"),
    ("Uwaga na oszustów. Podszywają się pod Orlen i oferują inwestycje", "", "pl"),
]


class ScopeTests(unittest.TestCase):
    def test_keep(self):
        for t, s, l in KEEP:
            self.assertEqual(scope.judge(t, "", s, l)[0], "keep", t)

    def test_drop(self):
        for t, s, l in DROP:
            self.assertEqual(scope.judge(t, "", s, l)[0], "drop", t)

    def test_generic_energy_is_not_enough(self):
        self.assertEqual(scope.judge("Poland’s Tusk sees clean energy as new growth engine", lang="en")[0], "unsure")

    def test_poland_only_in_summary_is_unsure(self):
        v, _ = scope.judge("Ontario agreements support European SMR roll-outs", "", "OPG and OSGE cooperate on Polish SMR projects", "en")
        self.assertEqual(v, "unsure")

    def test_official_publisher_kept(self):
        self.assertEqual(scope.judge("Komunikat OSP z dnia 18 listopada 2026 r. w sprawie zatwierdzenia zmian", "", "", "pl", "PSE")[0], "keep")

    def test_looks_polish(self):
        self.assertTrue(scope.looks_polish("Ptaki hamują wiatraki w Polsce"))
        self.assertTrue(scope.looks_polish("Rząd planuje 10 nowych elektrowni szczytowo-pompowych"))
        self.assertFalse(scope.looks_polish("Birds slow down windmills in Poland"))
        self.assertFalse(scope.looks_polish("PGE signs deal for the Żarnowiec battery storage project"))


# ── 2. translator ───────────────────────────────────────────────────────────
class TranslatorTests(unittest.TestCase):
    def setUp(self):
        translator._DEAD.clear(); translator._STATS.clear()
        self.saved = dict(translator.PROVIDERS); self.order = list(translator.ORDER)
        translator.ORDER[:] = ["google", "mymemory"]

    def tearDown(self):
        translator.PROVIDERS.clear(); translator.PROVIDERS.update(self.saved); translator.ORDER[:] = self.order

    def test_falls_back_when_first_provider_fails(self):
        def boom(t): raise OSError("429")
        translator.PROVIDERS["google"] = boom
        translator.PROVIDERS["mymemory"] = lambda t: "Birds slow down windmills"
        self.assertEqual(translator.translate(["Ptaki hamują wiatraki"], batch=False), ["Birds slow down windmills"])

    def test_rejects_untranslated_and_polish_output(self):
        translator.PROVIDERS["google"] = lambda t: t                                     # returns the input unchanged
        translator.PROVIDERS["mymemory"] = lambda t: "Rząd planuje nowe elektrownie w Polsce"   # still Polish
        self.assertEqual(translator.translate(["Rząd planuje nowe elektrownie w Polsce"], batch=False), [None])

    def test_empty_and_dash(self):
        translator.PROVIDERS["google"] = lambda t: "x"
        self.assertEqual(translator.translate(["", "-"], batch=False), ["", ""])

    def test_batch_line_mismatch_falls_back(self):
        calls = []
        def g(t):
            calls.append(t); return "One merged line only" if "\n" in t else "Wind farm approved"
        translator.PROVIDERS["google"] = g
        out = translator.translate(["Farma wiatrowa zatwierdzona", "Farma wiatrowa zatwierdzona dziś"])
        self.assertEqual(out, ["Wind farm approved", "Wind farm approved"])


# ── 3. article reader ───────────────────────────────────────────────────────
BODY = ("Spółka PGE podpisała umowę na budowę magazynu energii o mocy 200 MW w Żarnowcu. "
        "Inwestycja ma kosztować około 1,2 mld zł i zostanie ukończona w 2028 roku. "
        "Magazyn będzie współpracował z elektrownią szczytowo-pompową i wzmocni bezpieczeństwo systemu. "
        "Wykonawcą został konsorcjum z udziałem polskich firm, a finansowanie zapewnią środki własne i kredyt. "
        "Umowa przewiduje także serwis urządzeń przez dziesięć lat od uruchomienia magazynu energii.")
ARTICLE = "<html><head><meta property='og:description' content='PGE podpisała umowę na magazyn energii w Żarnowcu o mocy 200 MW dla systemu.'></head><body><article><h1>x</h1><p>%s</p><p>Drugi akapit tekstu z dodatkowymi informacjami o projekcie magazynu energii PGE w Żarnowcu.</p></article></body></html>" % BODY
PAYWALLED = ("<html><head><meta property='og:description' content='PGE podpisała umowę na magazyn energii w Żarnowcu o mocy 200 MW. Pierwsze szczegóły inwestycji ujawniamy tylko prenumeratorom.'>"
             "<script type='application/ld+json'>{\"@type\":\"NewsArticle\",\"isAccessibleForFree\":\"False\"}</script></head>"
             "<body><article><p>Treść dostępna tylko dla prenumeratorów. Wykup dostęp, aby przeczytać cały artykuł o magazynie energii PGE.</p></article></body></html>")
TITLE = "PGE podpisała umowę na magazyn energii w Żarnowcu"


class ReaderTests(unittest.TestCase):
    def test_extract_plain_article(self):
        ex = ar.extract(ARTICLE)
        self.assertGreaterEqual(ar.words(ex["lead"]), 60)
        self.assertFalse(ex["paywalled"])

    def test_extract_json_ld_body(self):
        page = "<html><script type='application/ld+json'>%s</script><body><div>menu</div></body></html>" % json.dumps({"@type": "NewsArticle", "articleBody": BODY})
        self.assertGreaterEqual(ar.words(ar.extract(page)["lead"]), 40)

    def test_paywall_detected(self):
        self.assertTrue(ar.extract(PAYWALLED)["paywalled"])

    def test_ladder_publisher(self):
        orig = ar.get
        ar.get = lambda url, *a, **k: (url, ARTICLE)
        try:
            r = ar.read("https://example.pl/a", TITLE)
        finally:
            ar.get = orig
        self.assertEqual((r["via"], r["basis"]), ("publisher", "article"))

    def test_ladder_paywall_uses_alternate_source(self):
        orig = ar.get
        rss = ("<rss><channel><item><title>PGE podpisała umowę na magazyn energii w Żarnowcu - Inny Portal</title>"
               "<link>https://www.bing.com/news/apiclick.aspx?ref=x&amp;url=https%3a%2f%2finny.example%2fpge-magazyn&amp;c=1</link></item></channel></rss>")

        def fake(url, *a, **k):
            if "paywalled.example" in url:
                return url, PAYWALLED
            if "bing.com/news/search" in url:
                return url, rss
            if "news.google.com/rss/search" in url:
                return url, "<rss/>"
            if "inny.example" in url:
                return url, ARTICLE
            raise OSError("404")
        ar.get = fake
        try:
            r = ar.read("https://paywalled.example/a", TITLE, "pl")
        finally:
            ar.get = orig
        self.assertEqual(r["via"], "alternate-source")
        self.assertEqual(r["basis"], "article")
        self.assertEqual(r["alt_url"], "https://inny.example/pge-magazyn")
        self.assertEqual(r["url"], "https://paywalled.example/a")          # the original link stays the primary link

    def test_ladder_teaser_when_nothing_else_works(self):
        orig = ar.get
        ar.get = lambda url, *a, **k: (url, PAYWALLED) if "paywalled.example" in url else (_ for _ in ()).throw(OSError("x"))
        try:
            r = ar.read("https://paywalled.example/a", TITLE, "pl")
        finally:
            ar.get = orig
        self.assertEqual(r["basis"], "teaser")
        self.assertGreaterEqual(ar.words(r["text"]), 15)

    def test_wrong_page_is_rejected(self):
        orig = ar.get
        ar.get = lambda url, *a, **k: (url, "<html><body><article>" + "<p>Cookie policy and unrelated text about football transfers and weather today in the region. </p>" * 12 + "</article></body></html>")
        try:
            r = ar.read("https://example.pl/a", TITLE, skip_alternates=True)
        finally:
            ar.get = orig
        self.assertEqual(r["text"], "")

    def test_extractive_summary_length(self):
        s = ar.extractive_summary(ar.extract(ARTICLE)["lead"], TITLE)
        self.assertTrue(40 <= ar.words(s) <= 115)


# ── 4. enrich ───────────────────────────────────────────────────────────────
def pl_item(**kw):
    s = {"id": "live-t1", "date": "2026-12-17", "title": TITLE, "summary": "", "lang": "pl", "publisher": "Test",
         "links": [{"label": "t", "url": "https://example.pl/a", "type": "press"}], "scope_status": "keep"}
    s.update(kw); return s


class EnrichTests(unittest.TestCase):
    def fake_translate(self, texts):
        return ["Translated: " + ("PGE signs agreement for a 200 MW battery storage in Zarnowiec " * (1 if len(t) < 120 else 3)).strip() if t else "" for t in texts]

    def test_polish_item_gets_translation_and_summary(self):
        s = pl_item()
        read = lambda url, title, lang, rss: {"text": BODY + " " + BODY, "url": url, "via": "publisher", "paywalled": False, "basis": "article"}
        tr = lambda texts: ["PGE signs a deal for a 200 MW battery storage project in Zarnowiec on the Baltic coast, the company said. " * 2 if len(t) > 150 else "PGE signs deal for battery storage in Zarnowiec" for t in texts]
        ok = en.enrich(s, read=read, translate=tr)
        self.assertTrue(ok)
        self.assertTrue(s["translated"])
        self.assertEqual(s["title_pl"], TITLE)
        self.assertEqual(s["summary_status"], "ready")
        self.assertFalse(scope.looks_polish(s["summary"]))
        self.assertTrue(s["summary_pl"])

    def test_unreadable_article_is_never_given_filler(self):
        s = pl_item(translated=True, title_pl=TITLE, title="PGE signs deal for battery storage")
        read = lambda *a: {"text": "", "url": "", "via": "", "paywalled": False, "basis": ""}
        for _ in range(en.MAX_TRIES):
            en.enrich(s, read=read, translate=lambda t: ["x"] * len(t))
        self.assertEqual(s["summary_status"], "unavailable")
        self.assertFalse(s.get("summary"))

    def test_translation_failure_keeps_item_untranslated(self):
        s = pl_item()
        read = lambda *a: {"text": BODY + " " + BODY, "url": "", "via": "publisher", "paywalled": False, "basis": "article"}
        en.enrich(s, read=read, translate=lambda t: [None] * len(t))
        self.assertFalse(s.get("translated"))
        self.assertFalse(s.get("summary"))                       # no Polish text in the English field

    def test_mark_statuses_removes_old_filler_and_polish_summary(self):
        a = pl_item(summary="Test reported on 17 Dec 2026: x. The full article could not be read automatically", summary_src="headline", summary_method="headline")
        b = pl_item(id="b", translated=True, summary="Spółka PGE podpisała umowę na budowę magazynu energii w Żarnowcu", summary_method="article")
        en.mark_statuses([a, b])
        self.assertEqual(a["summary"], ""); self.assertEqual(b["summary"], "")
        self.assertEqual(b["summary_status"], "pending")
        self.assertTrue(a.get("tr_pending"))


# ── 5. AI step ──────────────────────────────────────────────────────────────
class AiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        ai.DATA, ai.CACHE, ai.OVERRIDES = self.tmp / "signals.json", self.tmp / "ai.json", self.tmp / "ov.json"
        ai.ANTHROPIC_KEY, ai.GH_TOKEN = "k", ""
        ai.PAUSE = 0; ai.THREADS = 1; ai.BUDGET = 1e9; ai.MAX_CALLS = 100
        ai.ensure_text = lambda s: (BODY, "article", "https://example.pl/a")
        good_summary = ("PGE has signed a contract for a 200 MW battery storage facility at Zarnowiec. The investment is expected to cost about 1.2 billion zloty "
                        "and be finished in 2028. The storage will work together with the pumped-storage plant and strengthen system security. A consortium that includes "
                        "Polish firms will deliver it, financed from own funds and a loan. The contract also covers ten years of equipment servicing after start-up.")
        self.good = {"id": "live-t1", "relevant": True, "scope": "C", "reason": "", "headline": "PGE signs contract for 200 MW Zarnowiec battery storage",
                     "title_en": "PGE signed a contract for an energy storage in Zarnowiec", "summary": good_summary}
        self.out = {"id": "live-t2", "relevant": False, "reason": "sponsorship"}
        ai.call_ai = lambda system, payload: ("m", [self.good, self.out])
        sigs = [pl_item(), pl_item(id="live-t2", title="Sponsor sportu", scope_status="keep")]
        ai.DATA.write_text(json.dumps({"signals": sigs}), encoding="utf-8")

    def run_main(self):
        sys.argv = ["ai_rewrite.py"]; ai.main()
        return json.loads(ai.DATA.read_text(encoding="utf-8")), json.loads(ai.CACHE.read_text(encoding="utf-8"))

    def test_rewrite_and_exclude(self):
        doc, cache = self.run_main()
        ids = [s["id"] for s in doc["signals"]]
        self.assertEqual(ids, ["live-t1"])
        s = doc["signals"][0]
        self.assertEqual(s["display_title"], "PGE signs contract for 200 MW Zarnowiec battery storage")
        self.assertEqual(s["summary_status"], "ready"); self.assertEqual(s["scope_by"], "ai")
        self.assertTrue(s["translated"]); self.assertEqual(s["title_pl"], TITLE)
        self.assertIn("live-t2", cache["_excluded"])

    def test_invented_number_and_polish_summary_rejected(self):
        self.good["summary"] = "PGE will spend 9,999 million euro on the project, a figure that appears nowhere in the source text. " * 4
        doc, _ = self.run_main()
        self.assertFalse(doc["signals"][0].get("summary_ai"))
        self.good["summary"] = "Spółka PGE podpisała umowę na budowę magazynu energii w Żarnowcu i będzie nim zarządzać przez wiele lat. " * 4
        self.good["id"] = "live-t1"
        ai.DATA.write_text(json.dumps({"signals": [pl_item()]}), encoding="utf-8")
        ai.CACHE.unlink()
        doc, _ = self.run_main()
        self.assertFalse(doc["signals"][0].get("summary_ai"))

    def test_unsure_item_needs_ai_confirmation(self):
        ai.DATA.write_text(json.dumps({"signals": [pl_item(title="Poland Energy Information", title_pl="", lang="en", scope_status="unsure")]}), encoding="utf-8")
        self.good["relevant"] = None
        doc, _ = self.run_main()
        self.assertEqual(doc["signals"][0]["scope_status"], "unsure")

    def test_cache_is_reapplied_without_ai(self):
        self.run_main()
        ai.DATA.write_text(json.dumps({"signals": [pl_item(), pl_item(id="live-t2")]}), encoding="utf-8")   # fresh feed, fetcher re-added both
        ai.ANTHROPIC_KEY = ""
        doc, _ = self.run_main()
        self.assertEqual([s["id"] for s in doc["signals"]], ["live-t1"])
        self.assertEqual(doc["signals"][0]["summary_method"], "ai")


# ── 6. fetcher integration ──────────────────────────────────────────────────
class FetcherTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib
        cls.ff = importlib.import_module("feed_fetcher")

    def test_keep_enrichment_carries_ai_results(self):
        new = {"id": "a", "title": "x", "summary": "", "links": [{"url": "https://news.google.com/x"}]}
        old = {"a": {"id": "a", "summary_method": "ai", "summary": "English summary text", "title": "Eng", "title_pl": "Pol", "translated": True,
                     "display_title": "Rephrased", "summary_status": "ready", "scope_status": "keep", "scope_by": "ai", "article_url": "https://pub.pl/a"}}
        out = self.ff.keep_enrichment(new, old)
        self.assertEqual(out["display_title"], "Rephrased"); self.assertEqual(out["scope_by"], "ai")
        self.assertEqual(out["links"][0]["url"], "https://pub.pl/a"); self.assertTrue(out["translated"])

    def test_keep_headline_uses_shared_scope(self):
        self.assertTrue(self.ff.keep_headline("Rząd planuje 10 nowych elektrowni szczytowo-pompowych w Polsce", "pl"))
        self.assertFalse(self.ff.keep_headline("Budimex na TRAKO 2025: Zielona energia", "pl"))


if __name__ == "__main__":
    unittest.main()


# ── v13.4: duplicates, headline fallback, tighter scope, summary status ─────
class V134(unittest.TestCase):
    def test_foreign_project(self):
        self.assertEqual(scope.judge('Polish company SGE hopes to deploy 14 BWRX-300 reactors in U.K','','','en','Google News')[0],'drop')

    def _item(self, i, title, url, pub="wnp.pl", date="2026-12-22", **kw):
        s = {"id": i, "date": date, "title": title, "summary": "", "links": [{"url": url, "label": pub + " — article"}],
             "cos": [], "publisher": pub, "tier": "specialist", "lang": "pl"}
        s.update(kw)
        return s

    def test_scope_rejects_cars_chernobyl_foreign_csr(self):
        for t in ["Test szybkiego Peugeota 508 PSE z wtyczką", "Sarkofag nad elektrownią w Czarnobylu nie jest już szczelny",
                  "Fotowoltaika od ML System na budynku hotelu w Sztokholmie", "Recenzja gry Zapomniana kopalnia",
                  "PGE Toruń przekazało gminie 55 tys. zł na wsparcie rodzin w potrzebie"]:
            self.assertEqual(scope.judge(t, t, "", "pl")[0], "drop", t)

    def test_scope_keeps_demolition_and_nuclear_water_permit(self):
        for t in ["ZE PAK wstrzymał rozbiórkę byłej elektrowni Adamów",
                  "Elektrownia jądrowa w Choczewie: jest pozwolenie na ujęcie wody"]:
            self.assertEqual(scope.judge(t, t, "", "pl")[0], "keep", t)

    def test_dedupe_merges_identical_and_translated_pairs(self):
        import feed_fetcher as ff
        a = self._item("a", "Boom na spółdzielnie energetyczne w Polsce. Zostało tylko kilka miejsc", "https://x.pl/1")
        b = self._item("b", "Boom na spółdzielnie energetyczne w Polsce. Zostało tylko kilka miejsc", "https://x.pl/2")
        c = self._item("c", "Energy cooperatives boom in Poland, only a few places left", "https://y.pl/1", translated=True,
                       title_pl="Boom na spółdzielnie energetyczne w Polsce. Zostało tylko kilka miejsc")
        out = ff.dedupe([a, b, c])
        self.assertEqual(len(out), 1)

    def test_dedupe_keeps_different_stories(self):
        import feed_fetcher as ff
        a = self._item("a", "PGE signs contract for 200 MW battery storage at Zarnowiec", "https://x.pl/1", lang="en")
        b = self._item("b", "Tauron completes gas turbine installation at Jaworzno power plant", "https://x.pl/2", lang="en")
        self.assertEqual(len(ff.dedupe([a, b])), 2)

    def test_opinion_and_analysis_are_not_news(self):
        for t, pub in [("Jakóbik/Marszałkowski: Historia wciąż ciąży na Gazociągu Jamalskim (ANALIZA)", "BiznesAlert.pl"),
                       ("Sęk: Polski rynek fotowoltaiczny nadrabia zaległości (ROZMOWA)", "BiznesAlert.pl"),
                       ("Czy to koniec kopalni odkrywkowych w Polsce?", "Polityka.pl"),
                       ("Jak odliczyć od podatku panele fotowoltaiczne", "WysokieNapiecie"),
                       ("Opinion: Poland's grid needs more storage", "Energy Post")]:
            self.assertEqual(scope.judge(t, t, "", "pl", pub)[0], "drop", t)
        for t in ["Tauron potwierdza cyberatak. Mówi, co powinni zrobić klienci", "PGE podpisało umowę na magazyn energii 200 MW",
                  "URE: nowa taryfa dla Tauron Dystrybucja"]:
            self.assertEqual(scope.judge(t, t, "", "pl", "Money.pl")[0], "keep", t)

    def test_eu_wide_and_global_news_is_out_of_scope(self):
        for t in ["Renewable energy sources accounted for 50.7% of electricity production in the EU in Q3 2026 – Eurostat",
                  "Udział OZE w produkcji energii elektrycznej w UE wyniósł 50,7 proc. – Eurostat", "EU gas storage falls to 57.5% as winter withdrawals accelerate",
                  "Global coal demand set to hit a record 8.9 billion tonnes, IEA says"]:
            self.assertEqual(scope.judge(t, t, "", "pl", "PAP Biznes")[0], "drop", t)
        for t in ["The share of renewable energy in the EU rose to 26.6% in 2025, in Poland it was 16.9%", "Komisja Europejska zatwierdziła polski rynek mocy"]:
            self.assertEqual(scope.judge(t, t, "", "pl", "PAP Biznes")[0], "keep", t)

    def test_heat_pumps_only_as_market_policy_grid_news(self):
        for t in ["Pompy ciepła Stiebel Eltron w ofercie Corab", "Jak przygotować pompę ciepła do sezonu zimowego?", "Recenzja kompaktowej pompy ciepła od Panasonic"]:
            self.assertEqual(scope.judge(t, t, "", "pl", "Gramwzielone.pl")[0], "drop", t)
        for t in ["PGE Toruń uruchomi dwie wielkoskalowe pompy ciepła", "Nowe wymogi dla pomp ciepła w Prawie energetycznym", "Koniec dotacji do pomp ciepła w programie Czyste Powietrze"]:
            self.assertEqual(scope.judge(t, t, "", "pl", "Gramwzielone.pl")[0], "keep", t)

    def test_fact_headline_for_bond_story(self):
        import headline as hl
        h, how = hl.rephrase("Billions of zlotys for nuclear power in Poland. Construction of a nuclear power plant is gaining momentum",
                             "Another several billion zlotys have been allocated to one of the largest energy investments in Polish history. "
                             "Polskie Elektrownie Jądrowe (Polish Nuclear Power Plants) received PLN 8 billion in government bonds for further preparations "
                             "for the construction of the first nuclear power plant. The total value of the bonds transferred to date amounts to PLN 12.6 billion.")
        self.assertEqual(how, "rule-fact"); self.assertEqual(h, "Polskie Elektrownie Jądrowe received PLN 8 billion in government bonds")

    def test_analyst_views_rail_home_and_heat_pump_makers_are_out(self):
        for t, pub in [("The \"biggest failure\" hits the Polish energy market. We could miss important goals", "wnp.pl"),
                       ("There is no shortage of coal, but there is no shortage of wagons. Problems of the Polish energy sector", "Rzeczpospolita"),
                       ("From an \"energy vampire\" to class B. Almost 30 years of home modernization in numbers", "Gramwzielone.pl"),
                       ("LG to produce heat pumps in Poland", "Google News"), ("Photovoltaics can earn more. Analysts point to new opportunities", "wnp.pl")]:
            self.assertEqual(scope.judge(t, t, "", "pl", pub)[0], "drop", t)
        self.assertEqual(scope.judge("Poland approves draft revised NECP with 2030-2040 outlook", "", "", "pl", "PAP")[0], "keep")

    def test_ai_step_stops_at_its_deadline(self):
        import ai_rewrite as ar, time as _t
        old = ar.DEADLINE
        try:
            ar.DEADLINE = _t.time() - 1
            with self.assertRaises(ar.Stop):
                ar._check()
            ar.DEADLINE = _t.time() + 60
            ar._check()
        finally:
            ar.DEADLINE = old

    def test_headline_fallback(self):
        import headline as hl
        h, how = hl.rephrase("How will Poland cope with winter peaks?",
                             "Poland's grid operator PSE expects record demand of 27 GW in January, with reserves tight. Imports will help.")
        self.assertIn(how, ("rule-lead", "rule-fact")); self.assertIn("PSE", h); self.assertFalse(h.endswith("?"))
        h, how = hl.rephrase("PGE signs contract for 200 MW battery - wnp.pl", "")
        self.assertEqual(h, "PGE signs contract for 200 MW battery")

    def test_headline_apply_skips_untranslated_polish_and_ai(self):
        import headline as hl
        self.assertFalse(hl.apply({"lang": "pl", "title": "Polski tytuł", "summary": ""}))
        self.assertFalse(hl.apply({"lang": "en", "title": "Some English headline here", "display_method": "ai", "display_title": "X"}))
        s = {"lang": "en", "title": "Some English headline here today", "summary": ""}
        self.assertTrue(hl.apply(s)); self.assertTrue(s["display_title"])

    def test_translation_missing_is_pending_not_unavailable(self):
        s = {"summary": "", "summary_status": "unavailable", "summary_pl": " ".join(["słowo"] * 60)}
        self.assertEqual(en.status_of(s), "pending")


if __name__ == "__main__":
    unittest.main()
