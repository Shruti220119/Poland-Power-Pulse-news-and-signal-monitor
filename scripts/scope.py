"""Poland Power Pulse - scope.py v1.5 (24 Dec 2026, stdlib only)

ONE shared definition of "is this item inside the monitoring scope?", used by
  - feed_fetcher.py (admission of new items + clean-up of every stored item on every run)
  - ai_rewrite.py (rule pre-check before the AI judge, and the AI's own verdict is stored here too)
  - the dashboard (index.html applies the same status flags: items marked "out" are never shown)

An item is IN SCOPE only when BOTH are true:
  1. POLAND - the story is about Poland: Polish market, company, asset, place, regulator, government,
                  or (English/foreign sources) Poland is named in the headline / summary.
  2. POWER - it reports a concrete development in the Polish power sector: electricity generation,
                  grids, storage, renewables, nuclear, coal/gas/heat for power, power markets & prices,
                  energy policy and regulation, power-related companies and transactions.
Generic wording ("energy", "energetyka", a company name on its own), sport, CSR / sponsorship, culture,
lifestyle, consumer how-tos, opinion pieces, fuel retail, buses/rail, war/defence stories and stories about
other countries are NOT in scope.

judge() returns (verdict, why):
    "keep" - both tests passed on clear evidence
    "unsure" - one test is only weakly met; the AI step decides (hidden in the dashboard until it does)
    "drop" - clearly out of scope

v1.1 changes (regex fixes only):
  - POWER_STRONG: fixed "pumped- " -> pumped storage / pumped hydro / elektrownia szczytowo-pompowa
  - POWER_STRONG: fixed "coal- "   -> coal-fired / coal power / coal plant / coal unit / coal phase-out / coal exit
  - FOREIGN: "us"/"usa" now case-sensitive (US, USA) so the English word "us" is no longer treated as a country
  - FOREIGN: removed "indi\\w*" (matched individual, indicates, indirect); added Polish "indiach", "indyjs*"
  - HARD_OFF: "wystaw\\w*" narrowed to exhibition words (no longer drops "wystawiła", "wystawienie")
"""
import re

# ── helpers ────────────────────────────────────────────────────────────────
_PL_FOLD = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")


def fold(t):
    return (t or "").translate(_PL_FOLD)


def rx(*parts):
    return re.compile("|".join(parts), re.I)


# ── 1. POLAND ──────────────────────────────────────────────────────────────
POLAND_STRONG = rx(
    r"\bpoland\b", r"\bpoland['’]s\b", r"\bpolish\b", r"\bpolsk\w*", r"\bw polsce\b", r"\bpolak\w*", r"\bpolsc\w*",
    r"\bkse\b",
    r"\b(budryk|knur[oó]w\w*|pniówek|pniowek|bobrek|bogdanka|bełchat[oó]w\w*|belchat[oó]w\w*|turów|turow|kozienic\w*|połaniec|polaniec|opole power|jaworzn\w*|rybnik\w*|ostrołęk\w*|ostroleka|choczew\w*|lubiatowo|żarnowiec|zarnowiec|baltic power|baltica|bałtyk (ii|iii))\b",
    # Polish power-sector institutions and companies
    r"\b(pge|tauron|enea|energa|pgnig|pse|ure|tge|gaz-system|ze ?pak|polenergia|pej|pgg|bogdanka|jsw|"
    r"węglokoks|weglokoks|nabe|nfoś\w*|nfos\w*|osge|synthos green\w*|columbus|respect energy|polsat plus|"
    r"polimex\w*|mostostal\w*|rafako|budimex|bgk|pfr|kghm|azoty|orlen\w*|lotos|zmpd)\b",
    # Polish assets and projects
    r"baltic power", r"baltica", r"bałtyk\b|baltyk\b", r"baltic pipe", r"bc-wind", r"baltic east", r"lubiatow\w*",
    r"kopalin\w*", r"choczew\w*", r"żarnowiec|zarnowiec", r"bełchat\w*|belchat\w*", r"turów|turow\b", r"kozienic\w*",
    r"połaniec|polaniec", r"ostrołęk\w*|ostrolek\w*", r"rybnik\w*", r"jaworzn\w*", r"dolna odra|dolnej odry",
    r"świnouj\w*|swinouj\w*", r"pątnów|patnow", r"łagisz|lagisz", r"siersza", r"stalowa wola", r"gryfino",
    r"gdańsk|gdansk|gdyni\w*|szczecin\w*|warsaw|warszaw\w*|krak[oó]w|katowic\w*|wrocław\w*|wroclaw\w*|poznań|poznan\b|"
    r"łódź|lodz\b|lublin\w*|rzesz[oó]w|białystok|bialystok|olsztyn\w*|bydgoszcz\w*|toruń|torun\b|kielc\w*|opol[eu]\b|"
    r"płock|plock\b|silesia\w*|śląsk\w*|slask\w*|pomerani\w*|pomorz\w*|mazowie\w*|masovia\w*|wielkopolsk\w*|małopolsk\w*|"
    r"\bsejm\w*|\bsenat\w*|\bprezydent\w* (rp|polski)|rząd\w* (polsk|rp)|ministerstw\w* (klimatu|energii|aktyw)|"
    r"ministry of (climate|energy|state assets|industry)|\btusk\b|nawrocki|hennig-kloska|motyka\b|domański",
)

# a foreign country in the headline means the story is not about Poland unless Poland is named as well
FOREIGN = rx(
    r"\b(german\w*|niem(cy|iec|czech|iecki\w*)|czech\w*|czes\w*|lithuan\w*|litw\w*|litewsk\w*|ukrain\w*|slovak\w*|"
    r"słowac\w*|romani\w*|rumun\w*|spain|spanish|hiszpan\w*|portug\w*|swed\w*|szwec\w*|denmark|danish|dani[ai]|duńsk\w*|"
    r"norw\w*|finland|finnish|finlandi\w*|fińsk\w*|estoni\w*|eston\w*|latvi\w*|łotw\w*|france|french|francj\w*|francus\w*|"
    r"britain|british|\buk\b|u\.k\.?|england|scotland|wielk\w* brytani\w*|brytyjs\w*|ireland|irish|irlandi\w*|netherlands|dutch|"
    r"holandi\w*|belgi\w*|ital\w*|włosk\w*|włoch\w*|austri\w*|swiss|switzerland|szwajcar\w*|hungar\w*|węgier\w*|węgrz\w*|"
    r"bulgari\w*|bułgar\w*|greece|greek|grecj\w*|croati\w*|chorwac\w*|serbi\w*|slovenia\w*|turkey|turkish|turcj\w*|"
    r"united states|(?-i:USA?)|\bu\.s\.|america\w*|ameryk\w*|stan\w* zjednoczon\w*|texas|california|canad\w*|kanad\w*|"
    r"mexic\w*|meksyk\w*|brazil\w*|chile|china|chinese|chin(y|ach)|chińs\w*|japan\w*|japoni\w*|korea\w*|india|indian|"
    r"indi[ae]|indiach|indyjs\w*|australi\w*|vietnam\w*|taiwan\w*|africa\w*|afryk\w*|saudi|qatar\w*|katar\w*|emirat\w*|israel\w*|izrael\w*|"
    r"egypt\w*|kazakh\w*|azerbaij\w*|georgia|russia\w*|rosj\w*|rosyjs\w*|belarus\w*|białoru\w*|moldov\w*|scandinavi\w*|"
    r"\b(eu|ue)\b|\beuro(pe|pa|pean|pejsk\w*)\b|eurostat|\bunii europejskiej\b|unia europejska|global\w*|worldwide|\bworld\b|\bświat\w*|international|międzynarodow\w*|"
    r"skandynaw\w*|nordic|balkan\w*|bałkan\w*|baltic states|kaliningrad\w*|dubai|czarnoby\w*|chernobyl|fukushima|sztokholm\w*|stockholm|"
    r"\bterna\b|transgaz|zaporo\w*|zaporiz\w*|iran\w*|\birak\w*|syri\w*|wenezuel\w*|londyn\w*|london|pary[żz]\w*|berlin\w*|madryt\w*|rzym\w*|wiede[ńn]\w*|"
    r"pra(ga|dze|gi)\b|wilno|wilnie|ryga|rydze|tallinn\w*|kij[oó]w\w*|kyiv|moskw\w*|moscow|mi[ńn]sk\w*|bukareszt\w*|budapeszt\w*|niemc\w*|niemie\w*|chin\w*|ameryk\w*|japoni\w*|francj\w*|hiszpani\w*|włoch\w*|ukrain\w*|rosj\w*|litw\w*|słowac\w*|szwecj\w*|norwegi\w*|danii|finlandi\w*|malezj\w*)\b")

# ── 2. POWER SECTOR ────────────────────────────────────────────────────────
POWER_STRONG = rx(
    # English
    r"electricity", r"power (plant|station|market|grid|sector|price|system|unit|generation|purchase|demand|supply|project|company|producer|outage|cut|bill)s?",
    r"\bgrid\b", r"wind (farm|turbine|power|project|park|energy|auction|capacity)s?", r"offshore wind", r"onshore wind", r"windmill",
    r"\bwind\b.{0,25}\b(mw|gw|cfd|auction|permit|farm)", r"solar (farm|park|plant|panel|power|pv|project|capacity|energy|module)s?", r"\bpv\b", r"photovolt\w*", r"agri-?pv",
    r"battery (storage|park|project|system|energy)", r"energy storage", r"\bbess\b", r"pumped[- ]?(storage|hydro)\w*|elektrowni\w* szczytowo-pompow\w*", r"hydropower", r"hydro ?plant",
    r"nuclear", r"\bsolar\b", r"\bwind\b", r"\bcoal\b", r"\bbatter(y|ies)\b", r"\bmines?\b", r"\bmining\b", r"\bstorage\b", r"baltic pipe",
    r"\b(ostrołęk\w*|ostrolek\w*|bełchat\w*|belchat\w*|kozienic\w*|połaniec|polaniec|dolna odra|dolnej odry|pątnów|patnow|łagisz|lagisz|choczew\w*|lubiatow\w*|żarnowiec|zarnowiec|turów|turow|gryfino)\b",
    r"\benergi\b|\benerdze\b|\benergą\b|\benei\b|\bpge\w*|\btauron\w*", r"zużyci\w* (energii|prądu|gazu|ciepła)|zapotrzebowani\w* na (moc|energi|prąd|ciepło|gaz)|produkcj\w* (energii|prądu)|energi\w* (z wiatru|ze słońca)",
    r"rynk\w* (energii|prądu|gazu|ciepła|mocy|energetyczn\w*)",
    r"(cyber\w*|haker\w*|hack\w*|atak\w* na)\b.{0,60}(orlen|pge|tauron|enea|energa|pse|energy|energet\w*|grid|elektrown\w*)|(orlen|pge|tauron|enea|energa|pse|energy|energet\w*|grid|elektrown\w*).{0,60}(cyber\w*|haker\w*|hack\w*)",
    r"hydroelectric\w*", r"turbine\w*", r"gazoci[aą]g\w*|gazowni\w*|gazoport\w*|terminal\w* lng",
    r"zielon\w* energi\w*", r"energi\w* (odnawialn|słoneczn|wiatrow|jądrow|atomow|elektryczn|cieplna|z oze)\w*", r"morsk\w* energetyk\w*", r"wymian\w* energii|import\w* energii|eksport\w* energii",
    r"ciepł\w* systemow\w*|ciepło sieciowe|opłat\w* za (ciepło|emisj)\w*|emisj\w* co2|koszt\w* emisji", r"spalarni\w*|waste-to-energy|\bitpoe\b", r"hydrogen", r"\bgas\b", r"\blpg\b|\bcng\b",
    r"\bsmr\b", r"\bsmrs\b", r"reactor", r"\bap1000\b", r"bwrx", r"ccgt", r"ocgt", r"gas[- ]fired", r"gas turbine", r"gas (power|unit|plant|engine)",
    r"coal[- ](fired|power|plant|unit|phase[- ]?out|exit)\w*", r"lignite", r"\bchp\b", r"cogenerat\w*",
    r"district heat\w*", r"heat(ing)? (plant|network|system|sector|price|tariff|market)", r"heat pump", r"hydrogen (project|plant|hub|production|valley|electrolys)",
    r"electroly[sz]\w*", r"biomethane", r"biogas", r"biomass (plant|unit|power|boiler)", r"capacity (market|auction|payment|mechanism)",
    r"\bcfd\b", r"contracts? for difference", r"\bppa\b", r"(energy|electricity|gas|heat|power) tariff", r"tariffs? for (energy|electricity|gas|heat)",
    r"price (cap|freeze)", r"interconnector", r"transmission (grid|line|system|network|operator|investment)", r"distribution (grid|network|system|operator)",
    r"substation", r"curtail\w*", r"blackout", r"redispatch", r"balancing market", r"\bets\b", r"\bco2 (price|allowance)s?", r"carbon (price|market|allowance)s?",
    r"emission allowance", r"\bcbam\b", r"\bnecp\b", r"pep ?2040", r"\blng\b", r"\bfsru\b", r"gas (market|price|supply|import|pipeline|storage|grid|transmission|terminal)",
    r"data cent(er|re)s?", r"smart meter", r"prosumer", r"net[- ]billing", r"demand response", r"\bdsr\b", r"(ev|electric vehicle) charging", r"charging (station|point|infrastructure)",
    r"energy (law|act|regulat\w*|security|price|prices|bill|bills|tariff|transition|cluster|communit\w*|poverty|auction|market|company|companies|group|sector|policy|mix|minister|ministry|investment|infrastructure|system|crisis|storage)",
    r"renewable\w*", r"utilit(y|ies)", r"just transition", r"power purchase", r"energy[- ]intensive", r"power outage", r"grid connection",
    r"\bpse\b.{0,40}(grid|system|demand|capacity|record|outage|reserve)", r"\bure\b.{0,40}(tariff|decision|approv|licen)",
    # Polish
    r"prąd\w*|prad\b", r"energi[aię] elektryczn\w*", r"elektrown\w*", r"elektrociepł\w*|elektrociepl\w*", r"ciepłown\w*|cieplown\w*", r"ciepłownict\w*",
    r"farm\w* wiatrow\w*", r"wiatrak\w*", r"turbin\w* wiatrow\w*", r"energetyk\w* (wiatrow|jądrow|atomow|odnawialn|słoneczn|prosumenck|zawodow|cieplna)",
    r"morsk\w* farm\w*", r"offshore", r"fotowolt\w*", r"panel\w* (fotowolt|słonecz)\w*", r"magazyn\w* (energii|ciepła|prądu|bateri)\w*", r"bateri\w* (magazyn|energi)\w*",
    r"jądrow\w*", r"atomow\w*", r"reaktor\w*", r"\bsmr\b", r"\bwęgl\w*", r"\bwegl\w*", r"kopal(ni|ń)\w*", r"górnictw\w*|gornictw\w*", r"górnik\w*",
    r"kogenera\w*", r"blok\w* (gazow|węglow|energetyczn|parow)\w*", r"gazow\w*", r"\bgaz(u|em|ie|owi|y|ów)?\b", r"ceny? gazu", r"wodór|wodor\w*", r"biometan\w*", r"biogaz\w*", r"biomas\w*",
    r"sie(ć|ci|ciach|ciami) (elektro|energ|przesył|dystryb|ciepł|gaz)\w*", r"przesył\w*", r"dystrybucj\w*", r"operator\w* (system|sieci)\w*",
    r"rynek mocy|rynku mocy|rynkiem mocy", r"opłat\w* mocow\w*", r"aukcj\w* (oze|mocy|offshore|na)", r"kontrakt\w* różnicow\w*", r"taryf\w*", r"\boze\b", r"odnawialn\w*",
    r"cen\w* (energii|prądu|gazu|ciepła)", r"koszt\w* (energii|prądu)", r"rachunk\w* za (prąd|energię|gaz|ciepło)", r"centr\w* danych", r"licznik\w* (zdaln|inteligent|energii)",
    r"prosument\w*", r"net-billing", r"klaster\w* energ\w*", r"spółdziel\w* energ\w*", r"bilansow\w*", r"ubóstw\w* energ\w*", r"uprawnie\w* do emisji", r"\bets\b",
    r"transformacj\w* energetyczn\w*", r"bezpieczeństw\w* energetyczn\w*", r"pomp\w* ciepła", r"przyłącz\w*", r"ładowar\w*", r"stacj\w* ładowania", r"elektromobil\w*",
    r"sektor\w* energetyczn\w*", r"rynek\w* energii", r"rynek energetyczn\w*", r"spółk\w* energetyczn\w*", r"koncern\w* energetyczn\w*", r"polityk\w* energetyczn\w*", r"prawo energetyczne",
    r"ustaw\w* (o oze|wiatrakow|offshore|o rynku mocy|o cenach|o systemie)", r"energetyk\w*", r"energetyczn\w*",
    r"\b(pge|tauron|enea|energa|pgnig|pse|ure|tge|gaz-system|ze ?pak|polenergia|pej|pgg|bogdanka|węglokoks|nabe|baltic power|baltica|osge|synthos green\w*|bwrx\S*|polskie elektrownie)\b.{0,60}"
    r"(blok|moc|mw|gw|inwestycj|projekt|kontrakt|umow|przetarg|aukcj|przejęci|finansowa|kredyt|obligacj|wyniki|strategi|zysk|dywidend|transakcj|budow)\w*",
)

# power-sector-only companies / regulators: naming one is itself a power-sector topic
POWER_COMPANIES = rx(r"\b(pge|tauron|enea|energa|pse|ure|tge|ze ?pak|pej|polenergia|pgg|bogdanka|nabe|osge|westinghouse|bechtel|ge vernova|siemens energy|synthos green\w*|"
                     r"vestas|nordex|gamesa|fortum|engie|ørsted|orsted|rwe|statkraft|iberdrola|edpr|qair|ocean winds|baltic power|baltica|polskie elektrownie jądrowe|polska grupa energetyczna|polskie sieci elektroenergetyczne|urząd regulacji energetyki|towarow\w* giełd\w* energii)\b")
OFFICIAL_POWER_PUBLISHERS = rx(r"^(pse|ure|tge|gaz-system|pej|polskie elektrownie jądrowe|nabe|ministry of (climate|energy)|ministerstwo (klimatu|energii)|polish government|gov\.pl)")

# energy words that do not show the story is about the power sector by themselves
POWER_WEAK = rx(r"\bsieci\b|\bsieć\b", r"\benerg\w*", r"\bpower\b", r"\bheat\w*", r"\bciepł\w*", r"\bfuel\w*", r"\bpaliw\w*", r"\boil\b", r"\bropa\b|\bropy\b", r"\bklimat\w*", r"\bclimate\b", r"\bemisj\w*|\bemission\w*")

# ── 3. THINGS THAT ARE NEVER IN SCOPE (headline) ───────────────────────────
# opinion / interview / podcast / how-to pieces are not hard-dropped: the AI judges whether they report a concrete development
SOFT_FORMAT = rx(r"\bopinion\b|op-ed|felieton\w*|komentarz\w*|\bwywiad\w*|\binterview\b|\bpodcast\w*|webinar\w*|\[wywiad\]|\bwyw\b|\bseminarium\b|czy warto|"
                 r"jak wybrać|jak wybrac|poradnik\w*|krok po kroku|ile kosztuje|ile zapłacisz|how to choose|tips for|what you need to know|co trzeba o")
HARD_OFF = rx(
    # sport / entertainment / culture
    r"sponsor\w*", r"\bklub\w*", r"drużyn\w*|druzyn\w*", r"mecz\w*", r"\bliga\b|ligi\b|\bligę\b", r"esport|e-sport|league of legends|\bmsi\b",
    r"siatk\w*|piłk\w*|pilk\w*|koszyk\w*|hokej|żużel|zuzel|kibic\w*|zawodnik\w*|olimpi\w*|mistrzost\w*", r"\bsport\w*",
    r"ślepsk|luk lublin|\bsiatkark\w*|football|volleyball|basketball|handball|\bon loan\b|wisla plock|wisła płock|stadion\w*|stadium", r"tauron liga|pge narodow\w*|pge arena|orlen (wisła|wisla|team|oil)",
    r"koncert\w*|concert|festiwal\w*|festival|teatr\w*|muzeum|museum|\bwystaw(a|y|ie|ach|ę|ą|om|ami)\b|\bwystawienniczy\w*|exhibition|\bfilm\w*|serial|horror|\bkin(o|ie)\b|\brap(er\w*|ow\w*)?\b|voice of poland|\btalent\b",
    r"dla turystów|trasa turystyczna|wakacj\w*|holiday|camping|domki|pole campingowe|pomysł na|horoskop|pogoda na|weather forecast|konsultant\w* snu|\bsnu\b|constellation energy",
    # CSR / education / HR / lifestyle
    r"uczni\w*|szkoł\w*|\bschool|student\w*|dzieci\w*|children|młodzież\w*|youth|seniorz\w*|charit\w*|wolontar\w*|volunteer\w*|darowizn\w*|donat\w*|konkurs\w*|plebiscyt\w*|"
    r"nagrod\w* (dla|w konkursie)|ranking pracodaw\w*|employer brand|kobiet\w*|women in|dzień (dziecka|ziemi|wiatru)|world wind day|piknik\w*|festyn\w*|\bbal\b|bankiet\w*|"
    r"oferta pracy|\bjob\b|rekrutacj\w*|stypendi\w*|kariera|graduate program|development program|\bintern(ship)?\b|staż\w*|kierownik|kierowniczka|"
    r"partner(em)? (tygodnia|konferencji|wydarzenia)|\bpatron(em)?\b",
    # fraud warnings, list pages, consumer comparisons
    r"historia wypłat|payout history|historia dywidend|dividend history|notowania\b|kurs akcji|share price history|phishing|oszust\w*|podszywa\w*|\bscam\b|najnowsze wiadomości|strona \d+( z \d+)?|rejestr zmian|change log|archiwum|porównanie koszt\w*|czy się opłaca|torfu|\btop ?\d+\b|\bquiz\b",
    # fuel retail / transport / vehicles / consumer goods
    r"ceny paliw|stacj\w* paliw|\bpaliw\w* na stacj|benzyn\w*|olej napędow\w*|\bdiesel\b|\bpetrol\b|fuel price|paczk\w*|parcel|biedronk\w*|żabk\w*|"
    r"autobus\w*|\bbus(es)?\b|tramwaj\w*|pociąg\w*|\btrain\b|kolejow\w*|\bkolei\b|\brail\w*|samolot\w*|aircraft|airbus|toyota|"
    r"tesla model|car of the year|\btrako\b|\bmetro\b",
    r"nieruchomoś\w*|real estate|mieszkani\w*|housing|kryptowalut\w*|crypto\w*|bitcoin|venture capital|\bvc\b|startup|start-up",
    # history / misc
    r"\bwwii\b|world war|nazi|holocaust|reparation|warsaw uprising|powstani\w* warszawsk\w*|\b19(39|44|45)\b|historia kombinatu|\bhistory of\b",
    r"salt mine|kopalni\w* soli|wielick\w*|bochni\w*|\bsól\b|soli kamienn\w*|miedź|miedzi\b|kopalni\w* (miedzi|złota|sztuki)|jaskini\w*|ochry|nielegaln\w* kopaln\w*|kosmiczn\w*|\bspace (technolog|center|centre)",
    r"zmarł|nie żyje|\bdied\b|obituar\w*|wypad\w* drogow\w*|car crash|ewakuacj\w* rannego|\bpożar\w* (domu|mieszkania|lasu)|sanepid",
    r"energy drink|napoj\w*|\bkawa\b|sklep\w*|butl\w* (z gaz|gazow)|\bbutle\b|\bkuchen\w*|piec\w* (kaflow|na drewno)|kominek|kominki|\bgrill\w*|stanow\w* pracy|coaching",
    r"artificial intelligence|sztuczn\w* inteligencj\w*|chatgpt|\bai\b(?! data cent)",
    r"peugeot|\b508\b|test\w* samochod\w*|motoryzac\w*|\bsuv\b|ciężarówk\w*|\btrucks?\b|trucking|\bcarriers?\b|przewoźnik\w*|\blogisty\w*|spedyc\w*|\bnowa marka samochod\w*|car brand",
    r"przekaz\w+ .{0,50}(tys\.? ?zł|złotych|zlotych)|wspiera\w* (rodzin\w*|potrzebując\w*|mieszkańców)|families in need|dzielimy się ciepłem|we share the warmth|\bzbiórk\w*|"
    r"uzdatniania wody|water treatment|bezpieczeństwo wodne|water security",
    r"\bkolej(ow\w+|i|ą)\b|\bwagon\w*|\brailway\w*|\brail\b|\bzator\w* kolej\w*",
    r"home modernization|energy vampire|wampir\w* energetyczn\w*|dom\w* energooszczędn\w*|energooszczędn\w* dom\w*|modernizacj\w* dom\w*|energy[- ]saving home",
    r"recenzja gry|game review|\bgr[ay] (komputerow|planszow|wideo)\w*|\bgbx\b|technical analysis|analiza techniczna|smart gniazdk\w*",
    r"abortion|church|kośc(iół|iele|ioła)|\bpolice\b|policj\w*|murder|zabójstw\w*|\bcrime\b|przestęp\w*",
)
# war / defence / politics stories - only in scope with a concrete power-sector noun (not just "nuclear")
DEFENCE = rx(r"\bnato\b", r"military", r"\barmy\b", r"wojsk\w*", r"armi[ai]\b", r"missile|rakiet\w*", r"fighter jet|apache|\btanks?\b|czołg\w*", r"zbrojeni\w*|\bdefen[cs]e\b|obron\w*",
             r"nuclear (attack|weapon|bomb|strike|threat|war|response|deterrent|arms)|atak\w* nuklearn\w*|broń jądrow\w*|ukrain\w* (war|wojn\w*)|\bwar\b|wojn\w*|invasion|inwazj\w*|sabotage|sabotaż\w*",
             r"election\w*|wybor(y|ach|ów)\b|koalicj\w*|\bpis\b|konfederacj\w*|\blewica\b|\bpsl\b|polska 2050|presidential|prezydencki\w*|campaign|kampani\w*|\bpartia\b|party leader")
# hard industry nouns that rescue a defence/politics headline (power-sector infrastructure really is the subject)
INDUSTRY = rx(r"power (plant|station|grid|system)|elektrown\w*|\bgrid\b|sieć energ\w*|sieci energ\w*|energy (infrastructure|security|sector|system)|infrastruktur\w* (energet|krytycz)|cyber\w*.{0,40}(energ|grid|pse|tauron|pge|enea|orlen)|"
              r"(nuclear|jądrow\w*|atomow\w*) (power|plant|project|programme|program|reactor|energy|elektrown|energetyk)|elektrowni\w* (jądrow|atomow)|reaktor\w* (jądrow|atomow|smr)|\bsmr\b|\bpej\b|polskie elektrownie")
# an Orlen / PGNiG / Lotos headline with no electricity topic is fuel retail, refining or logistics
MULTI_ENERGY_CO = rx(r"\borlen\w*", r"\bpkn\b", r"\bpgnig\w*", r"\blotos\b", r"\bgaz-system\b")


def _head(*parts):
    return " ".join(p for p in parts if p).strip()


# v1.5: a Polish company's project abroad ("... to deploy reactors in the U.K.") is not Poland power-sector news
ABROAD = rx(r"\b(in|for|to|w|we|na|do)\s+(the\s+)?(u\.?k\.?|uk|britain|germany|lithuania|czech\w*|slovakia|romania|ukraine|spain|france|sweden|finland|estonia|latvia|usa?|u\.s\.|canada|india|japan|netherlands|bulgaria|hungary|niemczech|wielkiej brytanii|litwie|czechach|rumunii|ukrainie|szwecji|finlandii|estonii|łotwie|usa)\b")
IN_POLAND = rx(r"\bpoland\b|\bpolsk[aięą]\b|polsce|polski|cyberatak\w*|cyber ?attack|dla polski|polish (grid|market|power|nuclear|plant|project|system)|polski\w* (rynek|system|sieć)")

def _words(t):
    return len(re.findall(r"\w+", t or ""))


def poland_level(head, body="", lang="en"):
    """'strong' (headline names Poland / a Polish entity), 'implied' (Polish-language source, no foreign country),
       'body' (only the summary names Poland), or '' (no Polish link)."""
    h = _head(head)
    if POLAND_STRONG.search(h):
        return "strong"
    if FOREIGN.search(h):
        return "body" if POLAND_STRONG.search(body or "") else ""
    if lang == "pl":
        return "implied"
    return "body" if POLAND_STRONG.search(body or "") else ""


def power_level(head, body=""):
    h = _head(head)
    if POWER_STRONG.search(h) or POWER_COMPANIES.search(h):
        return "strong"
    if POWER_STRONG.search(body or ""):
        return "body"
    if POWER_WEAK.search(h):
        return "weak"
    return ""


# v1.3: the News Feed carries NEWS only - no opinion, commentary, analysis, interviews, explainers or how-to pieces.
OPINION = rx(r"[\[(]\s*(analiza|komentarz|opinia|wywiad|felieton|felietony|publicystyka|blog|podcast|rozmowa|raport specjalny|analysis|opinion|commentary|interview|op-ed)\s*[\])]",
             r"^\s*(analiza|komentarz|opinia|wywiad|felieton|rozmowa|analysis|opinion|commentary|interview|op-ed|editorial)\s*[:|\-–—]",
             r"\bop-ed\b|\bfelieton\w*|\bwywiad\w*|\binterview\b|\bpodcast\w*|\bwebinar\w*|\bpublicystyk\w*|\bkomentarz\w*|\bopinia\b|\bopinion\b|\bcommentary\b|\beditorial\b",
             r"\banalityk\w*|\banalysts?\b|\beksperc\w*|\bexperts?\b|\bzdaniem\b|target price|cena docelowa|według analityków",
             r"\"[^\"]{4,45}\".{0,70}\b(could|may|might|możemy|mogą|zagraża|uderza|hits|threat\w*)\b|\b(could|may) miss\b|zaprzepa\w+",
             r"\bpopieram\b|\buważam\b|moim zdaniem|w mojej opinii|\bI believe\b|\bmy view\b",
             r"\bjak (zgrać|połączyć|dobrać|zamontować|odliczyć|wybrać|założyć|złożyć|obliczyć|zmniejszyć|uzyskać|zacząć|oszczędzać|skorzystać)\b|\bile (kosztuj\w*|zarabia\w*|zapłacisz|można zarobić)\b|\bporadnik\w*|krok po kroku|\bhow to\b|\bexplained\b|what you need to know|\bczy warto\b|\bwarto\b.*\?")
QUESTION = re.compile(r"^(czy|dlaczego|co|kto|skąd|po co|czego|why|what|who|will|is|are|can|could|should|does|do)\b.*\?\s*$", re.I)
COLUMNIST = re.compile(r"^([A-ZŁŚŻĆ][a-ząćęłńóśźż]+)(/[A-ZŁŚŻĆ][a-ząćęłńóśźż]+)?:\s+\S")
SURNAME = re.compile(r"(ski|cki|dzki|zki|ska|cka|dzka|wicz|czyk|ik|yk|ak|ek|ewicz|owicz|man|ner)$")


def is_opinion(head, publisher=""):
    """Opinion / analysis / interview / explainer / how-to wording, a question headline, or an expert-column byline ('Jakóbik: ...')."""
    h = (head or "").strip()
    if OPINION.search(h) or QUESTION.match(h):
        return True
    m = COLUMNIST.match(h)
    if m and re.search(r"biznesalert|energetyka24|wysokienapiecie|wysokie napi|cire|rp\.pl|obserwator", (publisher or ""), re.I):
        names = [n for n in m.group(0).split(":")[0].split("/")]
        return all(SURNAME.search(n) for n in names)
    return False


GENERIC_MARKET = re.compile(r"gas market|rynek gazu|rynku gazu|gas prices?|ceny gazu|cen gazu|oil (market|prices?)|rynek ropy|rynku ropy|ceny ropy|ropa naftowa|oil and gas|"
                            r"coal (market|prices?)|rynek węgla|ceny węgla|lng (market|prices?)|fuel prices?|ceny paliw|prices of (gas|oil|coal)|brent|\bttf\b", re.I)
# v1.4: heat pumps are in the monitoring scope (section I) only as a power-market / policy / grid story - not as products, offers or installation advice.
HEATPUMP = re.compile(r"pomp\w* ciepła|pomp ciepla|heat pumps?\b", re.I)
HEATPUMP_NEWS = re.compile(r"program\w*|dotacj\w*|dopłat\w*|nabór|ustaw\w*|rozporządz\w*|regulac\w*|taryf\w*|przepis\w*|\bkpo\b|czyste powietrze|nfo[śs]igw|ets ?2|"
                           r"prawo energet\w*|prawie energet\w*|przył[ąa]cz\w*|connection|wielkoskal\w*|large-scale|ciepłown\w*|ciepłownicz\w*|district heat\w*|ogrzej\w*|zasad\w*|rules|podatk\w*|\btax\w*|opłat\w*|\bue chce|deklaracj\w*|ceeb|"
                           r"sprzeda[żz]\w*|rynek|rynku|statystyk\w*|\bpspc\b|\bpsg\b|\bsiec\w*|sieci|obciążeni\w*|zapotrzebowani\w*|moc\b|"
                           r"subsid\w*|subsidy|grant|policy|regulat\w*|tariff\w*|market|sales|demand|grid|load|programme|scheme|law|act\b", re.I)


def judge(title, title_pl="", summary="", lang="en", publisher=""):
    """Rule-based scope test on the headline (+ summary as supporting evidence). See module docstring."""
    head = _head(title_pl, title)  # Polish original and its translation are both inspected
    body = summary or ""
    official = bool(OFFICIAL_POWER_PUBLISHERS.search((publisher or "").strip()))
    if _words(head) < 3:
        return "drop", "headline too short to be news"
    m = HARD_OFF.search(head)
    if m:
        return "drop", f"off-topic wording: {m.group(0)[:30]}"
    if HEATPUMP.search(head) and not HEATPUMP_NEWS.search(head):
        return "drop", "heat pump product / offer / installation story - only market, policy and grid stories are in scope"
    if is_opinion(title_pl or title, publisher) or is_opinion(title, publisher):
        return "drop", "opinion / analysis / interview / how-to - the News Feed carries news only"
    if official:  # PSE / URE / TGE / PEJ / ministries: Polish and power by definition
        return "keep", ""
    pol = poland_level(head, body, lang)
    pwr = power_level(head, body)
    if ABROAD.search(head) and not IN_POLAND.search(head):
        return "drop", "project or deal abroad by a Polish company - not Poland power-sector news"
    if pol != "strong" and GENERIC_MARKET.search(head):   # v1.4: a gas / oil / coal market or price story needs Poland in the headline itself
        return "drop", "gas / oil / coal market story without Poland in the headline"
    if not pol:
        return "drop", "no Polish link"
    if not pwr:
        return "drop", "no power-sector topic"
    d = DEFENCE.search(head)
    if d and not INDUSTRY.search(head) and not POWER_STRONG.search(DEFENCE.sub(" ", head)):
        return "drop", f"defence/politics story: {d.group(0)[:30]}"
    if MULTI_ENERGY_CO.search(head) and pwr != "strong":
        return "drop", "multi-energy company without a power-sector topic"
    if pwr == "weak":
        return "unsure", "only generic energy wording"
    if SOFT_FORMAT.search(head):
        return "unsure", "opinion / interview / how-to format"
    if pol == "body":
        return "unsure", "Poland only mentioned in the summary"
    if pwr == "strong" or pol == "strong":
        return "keep", ""
    return "unsure", "weak evidence"


def judge_item(s):
    """Convenience wrapper for a signals.json item (uses the Polish original when stored)."""
    summ = "" if s.get("summary_src") == "headline" else (s.get("summary_pl") or s.get("summary") or "")
    return judge(s.get("title") or "", s.get("title_pl") or "", summ, s.get("lang", "en"), s.get("publisher", ""))


# ── Polish-text detector (used to make sure "translated" text really is English) ──
_PL_CHARS = re.compile(r"[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]")
_PL_WORDS = re.compile(r"\b(się|jest|nie|oraz|przez|dla|jako|który|która|które|będzie|została|zostanie|przy|także|również|już|ale|czy|"
                       r"może|mogą|ma|są|był|była|było|po|od|do|na|ze|we|to|tym|tego|spółk\w*|energii|mln|mld|zł)\b", re.I)
_EN_WORDS = re.compile(r"\b(the|and|of|to|in|for|with|is|are|was|were|will|has|have|on|by|from|that|this|its|as|at|an)\b", re.I)


def looks_polish(text):
    """True when the text is (mostly) Polish. Short texts need a Polish letter or clear Polish function words."""
    t = (text or "").strip()
    if not t:
        return False
    n = max(1, _words(t))
    pl = len(_PL_WORDS.findall(t)) + 2 * len(_PL_CHARS.findall(t)) / 3
    en = len(_EN_WORDS.findall(t))
    if _PL_CHARS.search(t) and en < n * 0.12:
        return True
    return pl > en * 1.5 and pl >= 2 / (1 + n / 12)


if __name__ == "__main__":
    import sys
    for a in sys.argv[1:]:
        print(judge(a, lang="pl" if _PL_CHARS.search(a) else "en"), "|", a)
