"""Period summaries: what rose in each domain this month, half-year and year.

Definitions (also in README.md):

WHAT IS SHOWN   per domain, the things with the most views in the period (weight on where most
                attention went), each marked "rising" (at least twice its usual level) or "steady".
                A steady thing is shown only when Current events links it to news in the period, and
                never when it is a website, app or service (ChatGPT, YouTube: news about them is about
                the company, while their views are people using them). The others are only named in a
                separate "evergreen" line. Name lists (Deaths in 2022, List of ...) are left out.
                Candidates per month: the 300 most viewed articles, the 150 most viewed rising ones, and
                each domain's 20 most viewed (so small domains such as health are not crowded out).
RISING     An article is rising in a month when its views that month are at least twice its usual
           level: the average of its monthly views over the 6 months before, scaled to the days the
           month has data for, plus a floor of 3 days at the top list's entry level (so an article
           that was never on the list cannot rise on a handful of views).  Per month, the 150 most
           viewed rising articles are kept.
THING      Rising articles of the same month are merged into one "thing" when
             - Current events files them under the same story that month, or
             - one Current events sentence that month links both, and their daily views move
               together (correlation >= 0.8), or
             - their names share a word (not a common one like "film" or "season") and their daily
               views move almost exactly together (correlation >= 0.9).
           Moving together alone is not enough: unrelated things often peak on the same day.
           A thing's domain is the domain holding most of its members' views.  When members still
           waiting for a domain hold more views than all classified members, it is "unclassified".
HALF, YEAR A thing's views in a half-year or year are the sum of its views in the months it was rising.
WHAT HAPPENED   up to 3 Current events sentences linked to the thing's articles inside the period,
                the most cited first, shown in date order.
WHAT FOLLOWED   Current events sentences linked to them after the period ended: how many, until
                when, and the latest two.
VIDEOS     videos from the channels in config/channels.json, published inside the period, whose title
           or chapter list names one of the thing's three main articles (for a steady thing: the title
           only, since names like ChatGPT come up in passing everywhere) (or whose first lines of
           description name it in full: several words, or a Chinese name):
           its English title, its Chinese names from Wikidata (simplified and traditional), and for a
           person also the surname alone.  Up to 4 per thing, most viewed first.  Each domain also
           lists the most viewed videos of its own channels in the period (shorts left out).
"""
import gzip
import json
import re
from collections import defaultdict
from datetime import date, timedelta

import numpy as np
import pyarrow as pa

from domains import DOMAINS, EXCLUDED, is_destination

try:
    from opencc import OpenCC
    _S, _T = OpenCC("t2s"), OpenCC("s2t")
except ImportError:          # without it, Chinese names match only in the form Wikidata gives
    _S = _T = None

PER_MONTH = 150     # rising articles kept per month
TOP_MONTH = 300     # most viewed articles kept per month, rising or not
PER_DOMAIN = 20     # and each domain's own 20 most viewed, so small domains are not crowded out
SHOW = 5            # things shown per domain and period

# Current events categories -> domain (for counting what was recorded as happening)
CATEGORY_DOMAIN = {
    "armed conflicts and attacks": "politics", "armed attacks and conflicts": "politics",
    "attacks and armed conflicts": "politics", "international relations": "politics",
    "politics and elections": "politics", "law and crime": "crime", "religion and politics": "politics",
    "arts and culture": "entertainment", "business and economy": "finance", "businesses and economy": "finance",
    "disasters and accidents": "disaster", "disasters and incidents": "disaster",
    "health and environment": "health", "science and technology": "science", "sports": "sports",
}

RISING_SQL = """
CREATE OR REPLACE TABLE article_month AS
SELECT date_trunc('month', date)::DATE AS m, article, sum(views) AS v, count(*) AS ndays
FROM top_daily GROUP BY ALL;

CREATE OR REPLACE TABLE month_info AS
SELECT date_trunc('month', date)::DATE AS m, 3 * avg(mn) AS floor, count(*) AS ndays,
       min(date) AS first_day, max(date) AS last_day
FROM (SELECT date, min(views) AS mn FROM top_daily GROUP BY date) GROUP BY ALL;

CREATE OR REPLACE TABLE rising AS
WITH r AS (
  SELECT a.m, a.article, a.v, a.ndays,
         coalesce(sum(b.v), 0) / 6
           * any_value(f.ndays) / day(last_day(a.m)) AS base,
         any_value(f.floor) AS floor
  FROM article_month a JOIN month_info f USING (m)
  LEFT JOIN article_month b ON b.article = a.article
       AND b.m BETWEEN a.m - INTERVAL 6 MONTH AND a.m - INTERVAL 1 MONTH
  GROUP BY a.m, a.article, a.v, a.ndays
)
, l AS (SELECT r.*, v / (base + floor) AS lift, coalesce(ad.domain, '?') AS dom
           FROM r LEFT JOIN article_domain ad USING (article))
SELECT * EXCLUDE (dom) FROM l
QUALIFY row_number() OVER (PARTITION BY m ORDER BY v DESC) <= {top_month}
     OR (lift >= 2 AND row_number() OVER (PARTITION BY m, lift >= 2 ORDER BY v DESC) <= {per_month})
     OR row_number() OVER (PARTITION BY m, dom ORDER BY v DESC) <= {per_domain};
"""


def q(con, sql, params=None):
    cur = con.execute(sql, params or [])
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def name(article):
    return article.replace("_", " ")


def clean(text):
    """Current events sentences come out of HTML with spaces before punctuation."""
    if not text:
        return text
    text = re.sub(r"\s+([,.;:!?)\]'’])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return text.strip()


COMMON = {"list", "film", "films", "series", "season", "show", "song", "album", "band", "united", "states",
          "state", "kingdom", "world", "national", "election", "elections", "president", "party", "people",
          "family", "death", "deaths", "killing", "murder", "case", "trial", "championship", "league",
          "football", "club", "team", "game", "games", "awards", "award", "cup", "american", "british",
          "english", "india", "indian", "king", "queen", "prince", "princess", "john", "james", "david",
          "michael", "robert", "william", "mary", "the", "and", "of", "in", "tv", "miniseries", "character",
          "filmography", "discography", "novel", "book", "video", "music", "university", "company", "war"}


def words(article):
    base = article.split("_(")[0].replace("_", " ").lower()
    return {w for w in re.findall(r"[^\W\d_]{4,}", base) if w not in COMMON}


LISTS = re.compile(r"^(Lists?_of_|Deaths_in_|Timeline_of_|\d{4}_in_)")


def norm_title(article):
    """'Punch_(monkey)' and 'Punch_the_Monkey' -> 'punch monkey'; 'explosions' -> 'explosion'."""
    t = re.sub(r"[()_,:]", " ", article.lower())
    w = [x[:-1] if len(x) > 3 and x.endswith("s") and not x.endswith("ss") else x
         for x in t.split() if x not in ("the", "a", "an", "of")]
    return " ".join(w)


class Union:
    def __init__(self, items):
        self.p = {i: i for i in items}

    def find(self, x):
        while self.p[x] != x:
            self.p[x] = self.p[self.p[x]]
            x = self.p[x]
        return x

    def join(self, a, b):
        self.p[self.find(a)] = self.find(b)


def month_things(con):
    """-> {month: [thing]}, thing = {title, members [(article, views)], views, lift, domain}"""
    # name lists ("Deaths in 2022", "List of ... films") are reference pages, not things that happened
    rising = [r for r in q(con, "SELECT m, article, v, lift, ndays FROM rising ORDER BY m, v DESC")
              if not LISTS.match(r["article"])]
    domain = dict(con.execute("SELECT article, domain FROM article_domain").fetchall())
    descs = dict(con.execute("SELECT article, description FROM article_domain").fetchall())
    auto = {r[0] for r in con.execute("SELECT article FROM automated").fetchall()}
    by_m = defaultdict(list)
    for r in rising:
        by_m[r["m"]].append(r)

    # daily views of every rising article in its month
    series = defaultdict(dict)
    for m, a, d, v in con.execute("""
        SELECT r.m, t.article, day(t.date) AS d, t.views FROM rising r
        JOIN top_daily t ON t.article = r.article AND date_trunc('month', t.date) = r.m""").fetchall():
        series[(m, a)][d] = v
    # the story each rising article is most often filed under that month
    story = {}
    for m, a, s in con.execute("""
        SELECT r.m, el.article, mode(e.story) FROM rising r
        JOIN event_links el ON el.article = r.article AND date_trunc('month', el.date) = r.m
        JOIN events e USING (event_id) WHERE e.story IS NOT NULL GROUP BY ALL""").fetchall():
        story[(m, a)] = s

    # pairs of rising articles linked in the same Current events sentence that month
    co = defaultdict(set)
    for m, a, b in con.execute("""
        WITH x AS (SELECT r.m, el.article, el.event_id FROM rising r
                   JOIN event_links el ON el.article = r.article AND date_trunc('month', el.date) = r.m)
        SELECT DISTINCT x.m, x.article, y.article FROM x JOIN x AS y
          ON x.event_id = y.event_id AND x.m = y.m AND x.article < y.article""").fetchall():
        co[m].add(frozenset((a, b)))

    out = {}
    for m, rows in by_m.items():
        arts = [r["article"] for r in rows]
        u = Union(arts)
        # same story, or the article is itself the story another one is filed under
        by_story = defaultdict(list)
        for a in arts:
            s = story.get((m, a))
            if s:
                by_story[s].append(a)
        for s, group in by_story.items():
            if s in u.p:
                group = group + [s]
            for a in group[1:]:
                u.join(a, group[0])
        # the same subject under two titles: "Punch (monkey)" and "Punch the Monkey"
        by_norm = defaultdict(list)
        for a in arts:
            by_norm[norm_title(a)].append(a)
        for group in by_norm.values():
            for a in group[1:]:
                u.join(a, group[0])
        # sentences linking both / shared name words, each confirmed by daily views moving together
        idx = {a: i for i, a in enumerate(arts)}
        mat = np.array([[series[(m, a)].get(d, 0) for d in range(1, 32)] for a in arts], dtype=float)
        with np.errstate(invalid="ignore", divide="ignore"):
            cc = np.nan_to_num(np.corrcoef(mat)) if len(arts) > 1 else np.ones((1, 1))
        ndays = {r["article"]: r["ndays"] for r in rows}
        lift = {r["article"]: r["lift"] for r in rows}
        ii, jj = np.where(np.triu(cc, 1) >= 0.8)          # only pairs that move together are checked
        for i, j in zip(ii, jj):
            a, b = arts[i], arts[j]
            if frozenset((a, b)) in co.get(m, ()):
                u.join(a, b)
            elif cc[i, j] >= 0.9 and ndays[a] >= 3 and ndays[b] >= 3 and words(a) & words(b):
                u.join(a, b)
            # same domain, both well above usual, and the same day of peak: one burst of attention
            # (the shadow libraries on 17 December 2026)
            elif (cc[i, j] >= 0.95 and lift[a] >= 3 and lift[b] >= 3 and domain.get(a) in DOMAINS
                  and domain.get(a) == domain.get(b) and int(mat[i].argmax()) == int(mat[j].argmax())):
                u.join(a, b)
        groups = defaultdict(list)
        for r in rows:
            groups[u.find(r["article"])].append(r)
        things = []
        for g in groups.values():
            g.sort(key=lambda r: -r["v"])
            members = [r["article"] for r in g]
            votes, waiting = defaultdict(int), 0
            for r in g:
                d = "automated" if r["article"] in auto else domain.get(r["article"])
                if d is None:
                    waiting += r["v"]
                else:
                    votes[d] += r["v"]
            ranked = sorted(votes.items(), key=lambda x: -x[1])
            if ranked and ranked[0][0] in EXCLUDED:
                continue
            in_dom = [(d, v) for d, v in ranked if d in DOMAINS]
            if waiting > sum(votes.values()):
                dom = "unclassified"
            elif ranked and ranked[0][0] not in DOMAINS and ranked[0][1] > sum(v for _, v in in_dom):
                dom = "other"           # mostly a place or a person outside the domains (New York City)
            elif in_dom:
                dom = in_dom[0][0]
            else:
                dom = "other"
            shared = {story.get((m, a)) for a in members} - {None}
            title = next((s for s in shared if s in members), None) or members[0]
            usual = sum(r["v"] / r["lift"] for r in g)          # the members' usual level, summed
            things.append({"title": title, "members": [(r["article"], r["v"]) for r in g],
                           "views": sum(r["v"] for r in g), "usual": usual,
                           "lift": sum(r["v"] for r in g) / usual, "domain": dom,
                           "dest": is_destination(g[0]["article"], descs.get(g[0]["article"]))})
        out[m] = sorted(things, key=lambda t: -t["views"])
    return out


def periods(months, latest):
    """month, half-year and year periods covered by the data, newest first."""
    first = min(months)
    out = []
    for m in months:
        end = (m.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
        out.append({"id": m.strftime("%Y-%m"), "kind": "month", "label": f"{m.year}年{m.month}月",
                    "start": m, "end": end, "months": [m]})
    for y in sorted({m.year for m in months}):
        for h, (a, b) in enumerate([(1, 6), (7, 12)]):
            ms = [m for m in months if m.year == y and a <= m.month <= b]
            if ms:
                out.append({"id": f"{y}-H{h + 1}", "kind": "half", "label": f"{y}年{'上' if h == 0 else '下'}半年",
                            "start": date(y, a, 1), "end": date(y, b, 30 if b == 6 else 31), "months": ms})
        ms = [m for m in months if m.year == y]
        out.append({"id": str(y), "kind": "year", "label": f"{y}年", "start": date(y, 1, 1),
                    "end": date(y, 12, 31), "months": ms})
    for p in out:
        p["partial"] = p["end"] > latest or p["start"] < first
        # the first 6 months of data have no full "usual level" to compare against
        p["short_baseline"] = p["start"] < (first.replace(day=1) + timedelta(days=183))
        p["data_end"] = min(p["end"], latest)
    return sorted(out, key=lambda p: (p["start"], {"month": 0, "half": 1, "year": 2}[p["kind"]]), reverse=True)


def period_things(p, by_month):
    if p["kind"] == "month":
        return by_month.get(p["months"][0], [])
    acc = {}
    for m in p["months"]:
        for t in by_month.get(m, []):
            a = acc.setdefault(t["title"], {"title": t["title"], "members": {}, "views": 0, "usual": 0, "dest": t["dest"],
                                            "domain": t["domain"], "peak": (0, m)})
            a["views"] += t["views"]
            a["usual"] += t["usual"]
            a["lift"] = a["views"] / a["usual"]
            for art, v in t["members"]:
                a["members"][art] = a["members"].get(art, 0) + v
            if t["views"] > a["peak"][0]:
                a["peak"] = (t["views"], m)
                a["domain"] = t["domain"]
    things = []
    for a in acc.values():
        a["members"] = sorted(a["members"].items(), key=lambda x: -x[1])
        things.append(a)
    return sorted(things, key=lambda t: -t["views"])



CJK = re.compile(r"[\u3400-\u9fff]")
CHAPTER = re.compile(r"^\s*\(?((?:\d{1,2}:)?\d{1,2}:\d{2})\)?\s*[-–—|:：]?\s*(.+?)\s*$")


def load_videos(raw_dir, config_path):
    """-> (videos sorted by time, {channel id: channel})"""
    chans = {}
    if config_path.exists():
        chans = {c["id"]: c for c in json.loads(config_path.read_text(encoding="utf-8"))["channels"]}
    vids, seen = [], set()
    for f in sorted((raw_dir / "channel_videos").glob("*/*.jsonl.gz")):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                v = json.loads(line)
                if v["id"] in seen or v["ch"] not in chans:
                    continue
                seen.add(v["id"])
                chapters = []
                for l in (v.get("desc") or "").splitlines():
                    m = CHAPTER.match(l)
                    if m and len(m.group(2)) > 1:
                        chapters.append([m.group(1), m.group(2)[:90]])
                v["date"] = date.fromisoformat(v["t"][:10])
                v["chapters"] = chapters
                v["text"] = " ".join([v.get("title") or "", " ".join(c[1] for c in chapters)]).lower()
                v["desc_text"] = (v.get("desc") or "")[:300].lower()
                vids.append(v)
    vids.sort(key=lambda v: v["date"])
    return vids, chans


def load_names(raw_dir):
    out = defaultdict(set)
    f = raw_dir / "names.jsonl.gz"
    if f.exists():
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                for n in r.get("zh") or []:
                    out[r["a"]].add(n)
                    if _S:
                        out[r["a"]] |= {_S.convert(n), _T.convert(n)}
    return out


def match_terms(article, description, zh):
    """Lower-case strings that name the article in a video title."""
    base = name(article).split(" (")[0]
    terms = set()
    if len(base) >= 4:
        terms.add(base.lower())
    person = bool(re.search(r"\b(born|\d{4}\s*[–-]\s*\d{4})", description or ""))
    if person and " " in base and len(base.split()[-1]) >= 5:
        terms.add(base.split()[-1].lower())          # "Altman"
    for n in zh.get(article, ()):
        n = re.sub(r"\s*[（(].*?[)）]\s*", "", n).strip()   # drop "(2022年至今)"
        if len(n) >= 3 or (len(n) >= 2 and not CJK.search(n)):
            terms.add(n.lower())
        if "·" in n and person:                     # 山姆·奧特曼 -> 奧特曼
            last = n.split("·")[-1]
            if len(last) >= 3:
                terms.add(last.lower())
    return terms


def term_regex(terms):
    """English names must match whole words ("dune" is not in "redundant"); Chinese names match anywhere."""
    if not terms:
        return None
    parts = [re.escape(t) if CJK.search(t) else r"(?<![\w])" + re.escape(t) + r"(?![\w])" for t in terms]
    return re.compile("|".join(sorted(parts, key=len, reverse=True)))


def in_period(vids, start, end):
    from bisect import bisect_left, bisect_right
    keys = [v["date"] for v in vids]
    return vids[bisect_left(keys, start):bisect_right(keys, end)]


def video_out(v, chans):
    return {"id": v["id"], "title": v.get("title"), "channel": chans[v["ch"]]["name"], "date": v["date"],
            "views": v.get("views"), "chapters": v["chapters"][:8]}


def build_summary(con, site_dir, raw_dir, latest):
    con.execute(RISING_SQL.format(per_month=PER_MONTH, top_month=TOP_MONTH, per_domain=PER_DOMAIN))
    by_month = month_things(con)
    if not by_month:
        return
    ps = periods(sorted(by_month), latest)
    desc = dict(con.execute("SELECT article, description FROM article_domain").fetchall())

    # (month, article) pairs with at least one Current events sentence that month
    news_ma = set(con.execute("""
        SELECT DISTINCT date_trunc('month', el.date)::DATE, el.article FROM event_links el
        WHERE el.article IN (SELECT article FROM rising)""").fetchall())

    # which things each period shows, per domain
    shown = []   # (pid, domain, rank, thing)
    for p in ps:
        per_dom, evergreen = defaultdict(list), defaultdict(list)
        for t in period_things(p, by_month):
            # a steady thing with no news in the period is a habit (YouTube, ChatGPT) or an evergreen
            # subject (Chernobyl, Cleopatra), not something happening: it is listed apart
            if t["lift"] < 2 and (t["dest"] or not any((m, a) in news_ma for m in p["months"] for a, _ in t["members"][:5])):
                if len(evergreen[t["domain"]]) < 5:
                    evergreen[t["domain"]].append(name(t["title"]))
                continue
            if len(per_dom[t["domain"]]) < SHOW:
                per_dom[t["domain"]].append(t)
        p["_things"], p["_evergreen"] = per_dom, evergreen
        for d, ts in per_dom.items():
            for i, t in enumerate(ts):
                shown.append((p, d, i, t))

    # events during and after each shown thing, in two set-based queries
    rows = [(p["id"], p["start"], p["data_end"], i_t, art)
            for i_t, (p, d, i, t) in enumerate(shown) for art, _ in t["members"][:8]]
    con.register("t_shown", pa.table({
        "pid": [r[0] for r in rows], "start": [r[1] for r in rows], "end": [r[2] for r in rows],
        "thing": [r[3] for r in rows], "article": [r[4] for r in rows]}))
    during = defaultdict(list)
    for r in q(con, """
        WITH x AS (
          SELECT DISTINCT s.thing, e.event_id, e.date, e.text, e.n_sources, e.story
          FROM t_shown s JOIN event_links el ON el.article = s.article AND el.date BETWEEN s.start AND s."end"
          JOIN events e ON e.event_id = el.event_id)
        SELECT * FROM x QUALIFY row_number() OVER (PARTITION BY thing ORDER BY n_sources DESC, date) <= 3"""):
        during[r["thing"]].append(r)
    after = {r["thing"]: r for r in q(con, """
        WITH x AS (
          SELECT DISTINCT s.thing, e.event_id, e.date, e.text
          FROM t_shown s JOIN event_links el ON el.article = s.article AND el.date > s."end"
          JOIN events e ON e.event_id = el.event_id)
        SELECT thing, count(*) AS n, max(date) AS last_date, max_by(text, date, 2) AS latest FROM x GROUP BY thing""")}

    # Google trending searches and YouTube trending titles that name the thing (recent periods only)
    trends = con.execute("SELECT DISTINCT fetched_at::DATE, lower(query) FROM trends").fetchall()
    yt = con.execute("""SELECT DISTINCT c.t::DATE, lower(v.title) FROM yt_chart c JOIN yt_video v USING (video)
                        UNION SELECT DISTINCT k.t::DATE, lower(v.title) FROM yt_cat k JOIN yt_video v USING (video)""").fetchall()
    signal_from = min([d for d, _ in trends] + [d for d, _ in yt], default=None)

    def mentions(rows_, p, terms):
        hits = set()
        for d, text in rows_:
            if p["start"] <= d <= p["end"] and any(t in text for t in terms):
                hits.add(text)
        return len(hits)

    # domain-level numbers per period
    month_dom = defaultdict(dict)
    for m, d, v in con.execute(f"""
        SELECT date_trunc('month', t.date)::DATE, coalesce(ad.domain, 'unclassified'), sum(t.views)
        FROM top_daily t LEFT JOIN article_domain ad USING (article) GROUP BY ALL""").fetchall():
        month_dom[m][d] = v
    month_ev = defaultdict(lambda: defaultdict(int))
    for m, c, n in con.execute("""SELECT date_trunc('month', date)::DATE, lower(category), count(*) FROM events
                                  WHERE category IS NOT NULL GROUP BY ALL""").fetchall():
        dd = CATEGORY_DOMAIN.get(c)
        if dd:
            month_ev[m][dd] += n

    def dom_stats(p):
        tot = defaultdict(int)
        ev = defaultdict(int)
        for m in p["months"]:
            for d, v in month_dom.get(m, {}).items():
                tot[d] += v
            for d, n in month_ev.get(m, {}).items():
                ev[d] += n
        all_v = sum(tot.values()) or 1
        cls = sum(v for d, v in tot.items() if d in DOMAINS) or 1
        cov = sum(v for d, v in tot.items() if d != "unclassified") / all_v
        return {d: tot.get(d, 0) / cls for d in DOMAINS}, ev, cov, tot

    # videos from the chosen channels
    vids, chans = load_videos(raw_dir, raw_dir.parent.parent / "config" / "channels.json")
    zh = load_names(raw_dir)
    vid_from = vids[0]["date"] if vids else None

    os_dir = site_dir / "summary"
    os_dir.mkdir(exist_ok=True)
    index = []
    idx_of = {id(t): k for k, (p, d, i, t) in enumerate(shown)}
    prev_of = {}
    by_kind = defaultdict(list)
    for p in sorted(ps, key=lambda p: p["start"]):
        by_kind[p["kind"]].append(p)
    for kind, lst in by_kind.items():
        for a, b in zip(lst, lst[1:]):
            prev_of[b["id"]] = a
    for p in ps:
        share, ev, cov, tot = dom_stats(p)
        pv = in_period(vids, p["start"], p["data_end"]) if vid_from and p["data_end"] >= vid_from else []
        long_pv = [v for v in pv if (v.get("dur") or 999) >= 60]       # leave shorts out
        used = set()
        prev_share = dom_stats(prev_of[p["id"]])[0] if p["id"] in prev_of else {}
        doms = {}
        for d in DOMAINS + ["unclassified"]:
            items = []
            for t in p["_things"].get(d, []):
                k = idx_of[id(t)]
                terms = [name(a).split(" (")[0].lower() for a, _ in t["members"][:3]]
                terms = [x for x in terms if len(x) >= 4]
                sig = None
                if signal_from and p["end"] >= signal_from and terms:
                    sig = {"google": mentions(trends, p, terms), "youtube": mentions(yt, p, terms)}
                af = after.get(k)
                vterms = set()
                for a, _ in t["members"][:3]:
                    vterms |= match_terms(a, desc.get(a), zh)
                rx = term_regex(vterms)
                # a description only counts when it names the thing in full (several words, or a
                # Chinese name): single words and surnames turn up in unrelated news round-ups
                rx_desc = term_regex({x for x in vterms if " " in x or (CJK.search(x) and len(x) >= 3)})
                if t["lift"] >= 2:
                    strong = [v for v in long_pv if rx and rx.search(v["text"])]
                    weak = [v for v in long_pv if rx_desc and v not in strong and rx_desc.search(v["desc_text"])]
                else:
                    # steady names (ChatGPT, YouTube, Google) are mentioned in passing everywhere:
                    # only videos whose title is about them count
                    strong = [v for v in long_pv if rx and rx.search((v.get("title") or "").lower())]
                    weak = []
                strong.sort(key=lambda v: -(v.get("views") or 0))
                weak.sort(key=lambda v: -(v.get("views") or 0))
                hits = strong + weak
                used.update(v["id"] for v in hits)
                items.append({
                    "title": name(t["title"]),
                    "article": t["members"][0][0],
                    "description": desc.get(t["members"][0][0]),
                    "views": t["views"], "lift": round(t["lift"], 1),
                    "status": "rising" if t["lift"] >= 2 else "steady",
                    "members": [[name(a), v] for a, v in t["members"][:8]],
                    "happened": [{"date": e["date"], "text": clean(e["text"]), "sources": e["n_sources"]}
                                 for e in sorted(during.get(k, []), key=lambda e: e["date"])],
                    "followed": None if not af else {"n": af["n"], "last": af["last_date"],
                                                     "latest": [clean(x) for x in af["latest"]]},
                    "signals": sig,
                    "videos": [video_out(v, chans) for v in hits[:4]],
                    "n_videos": len(hits),
                })
            if d == "unclassified" and not items:
                continue
            doms[d] = {"share": round(share.get(d, 0), 4), "share_prev": round(prev_share[d], 4) if d in prev_share else None,
                       "events": ev.get(d, 0), "items": items, "views": tot.get(d, 0),
                       "evergreen": p["_evergreen"].get(d, []),
                       "shown_share": round(sum(i["views"] for i in items) / tot[d], 3) if tot.get(d) else None}
        # what each domain's own channels talked about most, beyond the things above
        for d, D in doms.items():
            own = [v for v in long_pv if chans[v["ch"]].get("domain") == d and v["id"] not in used]
            own.sort(key=lambda v: -(v.get("views") or 0))
            D["channel_videos"] = [video_out(v, chans) for v in own[:5]]
        meta = {k: p[k] for k in ("id", "kind", "label", "start", "end", "data_end", "partial", "short_baseline")}
        meta["coverage"] = round(cov, 3)
        index.append(meta)
        (os_dir / f"{p['id']}.json").write_text(
            json.dumps({**meta, "domains": doms}, ensure_ascii=False, default=str, separators=(",", ":")), encoding="utf-8")
    (os_dir / "index.json").write_text(json.dumps(index, ensure_ascii=False, default=str, separators=(",", ":")), encoding="utf-8")

    # articles whose Chinese names the video matching needs, newest period first, for fetch_names.py
    names_wanted, seen_n = [], set()
    for p, d, i, t in sorted(shown, key=lambda x: x[0]["start"], reverse=True):
        for a, _ in t["members"][:3]:
            if a not in seen_n:
                seen_n.add(a)
                names_wanted.append(a)
    with open(raw_dir / "names_wanted.txt.gz", "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as fh:
        fh.write("\n".join(names_wanted).encode("utf-8"))

    # articles the summaries need a domain for, newest month first, for fetch_topics.py
    wanted = [r[0] for r in con.execute("""
        SELECT r.article FROM rising r LEFT JOIN article_domain ad USING (article)
        WHERE ad.article IS NULL GROUP BY r.article ORDER BY max(r.m) DESC, max(r.v) DESC""").fetchall()]
    # mtime=0: the file only changes (and gets committed) when the list does
    with open(raw_dir / "topics_wanted.txt.gz", "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", mtime=0) as fh:
        fh.write("\n".join(wanted).encode("utf-8"))
    return {"periods": len(ps), "things_shown": len(shown), "wanted": len(wanted),
            "videos": len(vids), "names_wanted": len(names_wanted)}
