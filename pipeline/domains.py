"""The eleven domains of attention, and how each source's own labels map onto them.

Wikipedia: Wikimedia's article topic model gives every article a few of ~64 topics with a
score (e.g. Culture.Sports 0.96). An article's domain is the domain whose mapped topics have
the highest summed score (so "film + comics + literature" beats a single stray topic).
Broad "catch-all" topics (ending in *) only count when nothing specific matched.

YouTube: every video has one category chosen by its uploader.
"""

DOMAINS = ["tech", "finance", "entertainment", "life", "sports", "politics", "crime", "science", "health", "civilization", "disaster"]
LABELS = {
    "tech": "科技", "finance": "金融", "entertainment": "娱乐", "life": "生活", "sports": "体育",
    "politics": "政治", "crime": "罪案与司法", "science": "科学", "health": "健康", "civilization": "文明", "disaster": "灾难与意外",
    "people": "人物", "places": "地方", "other": "其他",
    "adult": "成人内容", "disambig": "消歧义页", "automated": "疑似自动流量",
}
# not a domain of attention: shown apart and left out of every share
EXCLUDED = {"adult", "disambig", "automated"}

# Wikimedia article topics -> domain  (https://www.mediawiki.org/wiki/ORES/Articletopic)
TOPIC_DOMAIN = {
    # tech
    "STEM.Computing": "tech", "STEM.Technology": "tech", "STEM.Engineering": "tech",
    "Culture.Media.Software": "tech",
    # finance
    "History_and_Society.Business_and_economics": "finance",
    # entertainment
    "Culture.Media.Films": "entertainment", "Culture.Media.Television": "entertainment",
    "Culture.Media.Music": "entertainment", "Culture.Media.Video_games": "entertainment",
    "Culture.Media.Entertainment": "entertainment", "Culture.Media.Radio": "entertainment",
    "Culture.Media.Books": "entertainment", "Culture.Literature": "entertainment",
    "Culture.Performing_arts": "entertainment", "Culture.Visual_arts.Comics_and_Anime": "entertainment",
    "Culture.Internet_culture": "entertainment",  # memes, influencers, streaming culture
    # life: what a person meets in daily life
    "Culture.Food_and_drink": "life", "Culture.Visual_arts.Fashion": "life",
    "History_and_Society.Transportation": "life", "Culture.Visual_arts.Architecture": "life",
    # sports
    "Culture.Sports": "sports",
    # politics: governments, elections, conflict, law
    "History_and_Society.Politics_and_government": "politics", "History_and_Society.Military_and_warfare": "politics",
    # science
    "STEM.Biology": "science", "STEM.Chemistry": "science", "STEM.Physics": "science",
    "STEM.Mathematics": "science", "STEM.Space": "science", "STEM.Libraries_&_Information": "science",
    "STEM.Earth_and_environment": "science",  # geology, climate science, ecology
    # health
    "STEM.Medicine_&_Health": "health",
    # civilization: humanity's long-run progress or decline
    "History_and_Society.History": "civilization", "History_and_Society.Society": "civilization",
    "History_and_Society.Education": "civilization", "Culture.Philosophy_and_religion": "civilization",
    "Culture.Linguistics": "civilization",
}
# catch-all topics: used only when no specific topic above matched
FALLBACK = {
    "Culture.Media.Media*": "entertainment", "Culture.Visual_arts.Visual_arts*": "entertainment",
    "STEM.STEM*": "science", "Culture.Biography.Biography*": "people", "Culture.Biography.Women": "people",
}


import re

NOT_DISASTER = re.compile(r"weapon|\bbomb\b|missile|munition|\bdevice\b", re.I)
NOT_CRIME = re.compile(r"politic|president|prime minister|minister|senator|assassinat|terror|militant|insurgen|war crime|clinical", re.I)
NOT_ADULT = re.compile(r"regulation|proposal|legislation|\blaws?\b|(?<!sex )\bact\b|anti-|activis|campaign|detection|group|"
                       r"legal|minimum age|age of consent|criminal|\bcase\b|\brape\b|provision|\bgods?\b|goddess|ancient|priest", re.I)

# Second opinion from the article's one-line Wikipedia description ("Prime Minister of Israel",
# "2012 mass shooting in Connecticut"). The topic model is weak on people and on crime, so the
# description decides when the model only says "a biography" or "a place". Checked in this order.
DESC_RULES = [
    ("disambig", r"topics referred to by the same term|disambiguation"),
    ("adult", r"pornograph|adult (video|film|website|entertainment)|sex (website|site)|\bporn|"
              r"sexual (activity|practice|act)|sex act|sex position|\bfetish|paraphilia|\berotic"),
    ("disaster", r"disaster|earthquake|tsunami|flood|hurricane|typhoon|cyclone|tornado|wildfire|bushfire|eruption|"
                 r"landslide|avalanche|drought|famine|heatwave|heat wave|explosion|blast|(?<!market )(?<!stock )crash|"
                 r"derailment|shipwreck|capsiz|sinking|(building|bridge|structural|mine|dam|stadium|roof) collapse|"
                 r"stampede|accident|\bfire\b|blaze|power outage|blackout|oil spill|(gas|chemical|radiation) leak"),
    ("sports", r"footballer|football|soccer|basketball|baseball|cricket|boxer|boxing|wrestl|martial art|ufc|athlete|"
               r"tennis|golfer|racing|swimmer|olympi|sprinter|cyclist|coach|quarterback|\bplayer\b|sports?\b|"
               r"\bcup\b|championship|\bleague\b|tournament|grand prix|darts|snooker|chess"),
    ("entertainment", r"\bactor|actress|singer|rapper|musician|\bband\b|songwriter|composer|\bfilm|television|"
                      r"\btv\b|presenter|comedian|\bmodel\b|youtuber|streamer|influencer|video game|\balbum|pageant|"
                      r"\bsong\b|novel|\bdirector|anime|manga|reality show|pornographic|media personality|celebrity|"
                      r"photographer|painter|\bartist|sculptor|illustrator|cartoonist"),
    ("tech", r"software|computer|\bai\b|artificial intelligence|technology|internet|website|programm|smartphone|"
             r"semiconductor|cryptograph|robot|encyclopedia|chatbot|social network|social media|search engine|"
             r"web browser|messaging|video-sharing|streaming service"),
    ("finance", r"business|executive|investor|entrepreneur|billionaire|company|corporation|currency|\bbank|"
                r"economist|financ|stock|conglomerate|retailer|industrialist|tycoon|magnate"),
    # crime and justice: murders, disappearances, fraud, trials. Terrorism, war and assassinations
    # of politicians stay with politics.
    ("crime", r"murder|homicide|filicide|infanticide|parricide|anti-drug|drug traffick|narco|\bkillings?\b|killing of|\bkiller\b|serial|kidnap|abduct|disappearance|"
              r"stabbing|(?<!military )shooting|\bshooter|robbery|heist|\btheft|fraud|\bscam|ponzi|embezzl|"
              r"brib|gangster|mobster|\bmafia|cartel|drug lord|trafficker|\bcrime|criminal|convicted|sentenced|"
              r"\btrial\b|court case|lawsuit|legal case|\bprison|inmate|death row|\bcult\b|true crime"),
    ("health", r"physician|disease|disorder|syndrome|medication|\bdrug\b|virus|infection|medical|surgeon|"
               r"pandemic|epidemic|vaccine"),
    ("science", r"scientist|physicist|chemist|biologist|astronom|mathematician|species|genus|planet|asteroid|"
                r"spacecraft|space probe|chemical element|mineral|volcano\b|geolog"),
    ("life", r"\bchef|food|dish\b|cuisine|drink|beverage|restaurant|fashion|\bcar\b|automobile|vehicle|airline|"
             r"airport|hotel|holiday|festival|\bdog\b|\bcat\b|\bbrand\b|retail"),
    ("politics", r"far-right|far-left|nationalist|militant|extremist|insurgen|separatist|armed conflict|"
                 r"\bconflict\b|invasion|ceasefire"),
    ("civilization", r"historian|philosopher|relig|saint|church|bishop|\bpope|activist|human rights|indigenous|"
                     r"language|empire|dynasty|ancient|civiliz|oldest|education|universit|climate|environmental"),
    ("politics", r"president|prime minister|politician|minister|senator|congress|parliament|member of the|governor|"
                 r"mayor|election|referendum|political|diplomat|monarch|\bking\b|\bqueen\b|prince|military|"
                 r"\bgeneral\b|\barmy\b|\bwar\b|battle|soldier|lawyer|prosecutor|attorney|judge|\bcourt|"
                 r"bombing|attack|massacre|terror|assassinat|riot|protest|"
                 r"spy|police|government|policy|sanction"),
]
DESC_RULES = [(d, re.compile(rx, re.I)) for d, rx in DESC_RULES]


ADULT_TITLES = {".xxx", "Pornography", "XXX", "XNXX", "XHamster", "XVideos", "Pornhub", "Beeg", "OnlyFans", "Chaturbate", "Stripchat", "SpankBang", "YouPorn", "RedTube"}


def domain_from_desc(desc):
    if not desc:
        return None
    for d, rx in DESC_RULES:
        if rx.search(desc):
            # laws, campaigns and groups *about* pornography are policy and society, not adult content
            if d == "adult" and NOT_ADULT.search(desc):
                continue
            if d == "disaster" and NOT_DISASTER.search(desc):
                continue
            # killings of political figures and terrorist attacks are politics, not crime
            if d == "crime" and NOT_CRIME.search(desc):
                continue
            return d
    return None


# a country, city or region: not one of the domains, whatever its article links to
PLACE = re.compile(r"^(sovereign )?(country|city|town|village|capital|state|province|region|island|municipality|"
                   r"county|district|archipelago)\b|\b(country|city|capital|town|state|province|island|region) (in|of)\b|"
                   r"most populous city", re.I)
# a film, series, album or game: entertainment, even when its subject is history or war
MEDIA_WORK = re.compile(r"\b(film|television series|tv series|miniseries|sitcom|soap opera|album|song|video game|"
                        r"novel|musical|web series|anime|manga|documentary)\b", re.I)
# websites, apps and services people use every day: they are habits, not happenings, so they only
# count in summaries when clearly above their usual level
DEST_TITLES = {"Google", "Wikipedia", "Internet", "Wiki", "YouTube", "Main_Page", "Amazon_(company)"}
DESTINATION = re.compile(r"website|web site|search engine|web browser|\bbrowser\b|chatbot|video.sharing|social media|"
                         r"social network|networking service|email service|webmail|messaging|encyclopedia|"
                         r"streaming (service|platform)|operating system|office (suite|software)|\bsoftware\b|\bapp\b|"
                         r"platform|file.sharing|file hosting|search|translation service|online (service|marketplace)", re.I)


def is_destination(article, desc):
    return article in DEST_TITLES or bool(desc and DESTINATION.search(desc))


def classify(topics, desc=None, article=None):
    """-> (domain, how): how is 'model', 'description', 'model (broad)' or 'list'."""
    if article in ADULT_TITLES:      # exact titles only: "XXX (2002 film)" is an action film
        return "adult", "list"
    by_desc = domain_from_desc(desc)
    is_person = any(t in ("Culture.Biography.Biography*", "Culture.Biography.Women") and s >= 0.4 for t, s in topics)
    if by_desc in EXCLUDED:
        return by_desc, "description"
    # a disaster film or a crime drama is a film
    if not is_person and desc and MEDIA_WORK.search(desc) and not re.search(r"\b(19|20)\d\d (killing|murder|shooting|attack)", desc):
        return "entertainment", "description"
    # disasters and crimes are named plainly in descriptions, and the topic model has no topic for
    # them, so the description decides first
    if by_desc in ("disaster", "crime"):
        return by_desc, "description"
    # for people, the description names their occupation, which says more than the topics
    # their article links to (an actress who campaigns on social issues is still an actress)
    if is_person and by_desc:
        return by_desc, "description"
    if not is_person and desc and PLACE.search(desc):
        return "places", "description"
    d = domain_of(topics)
    if d in TOPIC_DOMAIN.values() and _specific(topics):
        return d, "model"
    if by_desc:
        return by_desc, "description"
    return d, "model (broad)"


def _specific(topics, threshold=0.3):
    return any(t in TOPIC_DOMAIN and s >= threshold for t, s in topics)


def domain_of(topics, threshold=0.3):
    """topics: [[name, score], ...] -> domain id."""
    for table in (TOPIC_DOMAIN, FALLBACK):
        total = {}
        for t, s in topics:
            if t in table and s >= threshold:
                total[table[t]] = total.get(table[t], 0) + s
        if total:
            return max(total, key=total.get)
    if any(t.startswith("Geography.") for t, _ in topics):
        return "places"
    return "other"


# YouTube video categories -> domain
YOUTUBE_DOMAIN = {
    "1": "entertainment",   # Film & Animation
    "2": "life",            # Autos & Vehicles
    "10": "entertainment",  # Music
    "15": "life",           # Pets & Animals
    "17": "sports",         # Sports
    "19": "life",           # Travel & Events
    "20": "entertainment",  # Gaming
    "22": "other",          # People & Blogs (vlogs: too mixed to place)
    "23": "entertainment",  # Comedy
    "24": "entertainment",  # Entertainment
    "25": "politics",       # News & Politics
    "26": "life",           # Howto & Style
    "27": "science",        # Education
    "28": "tech",           # Science & Technology
    "29": "civilization",   # Nonprofits & Activism
}
