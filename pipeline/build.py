"""Build: raw files -> DuckDB -> marts -> site/data/ (what the website reads).

Definitions live here and in README.md, in one place:

ATTENTION  = Wikipedia daily pageviews (real counts) + Google trending searches (approximate, hourly snapshots).
REALITY    = Wikipedia "Current events": what editors, citing news sources, record as having happened.
STORY      = the deepest story heading an event is filed under (e.g. "Kyiv strikes").
IMPACT     = how much reality a story produced: days it was active, number of events, number of
             news sources cited, and the largest death toll it reported.  Each is turned into a
             percentile among all stories and the four are averaged (0..1).
ATTENTION  = total pageviews of the story's own article from its first event to 30 days after its
             last, as a percentile among all stories (0..1).
UNDERESTIMATED = impact >= 0.70 and attention <= 0.30.  Patterns:
             never_seen   peak daily views stayed under 5,000
             faded_early  attention peaked in the first week, is now under 10% of that peak,
                          but events were still being recorded in the last 14 days
             late         attention peaked more than 14 days after the first event
"""
import gzip
import json
from datetime import date, timedelta
from pathlib import Path

import duckdb
import pyarrow as pa

from parse_events import parse_all
from domains import ADULT_TITLES, DOMAINS, EXCLUDED, LABELS, YOUTUBE_DOMAIN, classify, is_destination
from summary import LISTS, build_summary

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
SITE = ROOT / "site" / "data"
DB = ROOT / "data" / "attention_flow.duckdb"

NOISE = r"^(Special|Wikipedia|Portal|File|Help|Template|Category|User|Talk|Draft|Module|MediaWiki|Book|Media|[A-Za-z_]+_talk):"


def load(con):
    # --- attention: daily top 1000 ---------------------------------------
    rows, mob = [], []
    for f in sorted((RAW / "top").glob("*/*.json.gz")):
        d = f"{f.parent.name}-{f.name[:5]}"
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            j = json.load(fh)
        if isinstance(j, list):          # old format: [[article, views, rank], ...], no mobile list
            j = {"all": [[a, v] for a, v, *_ in j], "mobile": []}
        rows += [(d, a, v) for a, v in j["all"]]
        mob += [(d, a, v) for a, v in j["mobile"]]
    cols = ["date", "article", "views"]
    con.register("t_top", pa.table({k: [r[i] for r in rows] for i, k in enumerate(cols)}))
    con.register("t_mob", pa.table({k: [r[i] for r in mob] for i, k in enumerate(cols)},
                                   schema=pa.schema([("date", pa.string()), ("article", pa.string()), ("views", pa.int64())])))
    con.execute("CREATE OR REPLACE TABLE raw_top AS SELECT date::DATE AS date, article, views::BIGINT AS views FROM t_top")
    con.execute("CREATE OR REPLACE TABLE raw_mobile AS SELECT date::DATE AS date, article, views::BIGINT AS views FROM t_mob")
    # Bot check. mobile_share is the mobile part of an article's views. If the article is missing from
    # that day's mobile top-1000, its mobile views are below the list's smallest entry, so we use that
    # smallest entry as an upper bound. Under 10% mobile => suspected automated traffic.
    con.execute(f"""
        CREATE OR REPLACE TABLE top_checked AS
        WITH floor AS (SELECT date, min(views) AS min_mobile FROM raw_mobile GROUP BY date)
        SELECT t.date, t.article, t.views,
               CASE WHEN f.date IS NULL THEN NULL
                    ELSE least(coalesce(m.views, f.min_mobile)::DOUBLE / t.views, 1) END AS mobile_share,
               t.article IN ('Main_Page', '-', 'Undefined') OR regexp_matches(t.article, '{NOISE}') AS is_noise
        FROM raw_top t
        LEFT JOIN floor f USING (date)
        LEFT JOIN raw_mobile m USING (date, article)""")
    # Partial automated traffic. Bots often fade out instead of stopping, and on the way down an
    # article's mobile share climbs back above 10% while most of its views are still automated
    # (Google Chrome, Jan-Feb 2026: 40,000 a day at 17% mobile, against 11,000 at 55% when normal).
    # The mobile views stay at the human level, so on days when the mobile share is under half the
    # article's usual share, the human views are estimated as mobile views / usual share.
    con.execute("""
        CREATE OR REPLACE TABLE usual_mobile AS
        SELECT article, quantile_cont(mobile_share, 0.75) AS usual, count(*) AS n
        FROM top_checked WHERE mobile_share IS NOT NULL AND NOT is_noise
        GROUP BY article HAVING count(*) >= 20""")
    con.execute("""
        CREATE OR REPLACE TABLE top_daily AS
        WITH a AS (
          SELECT t.date, t.article, t.views AS raw_views, t.mobile_share,
                 CASE WHEN u.usual >= 0.2 AND t.mobile_share < 0.5 * u.usual
                      THEN least(t.views, round(t.views * t.mobile_share / u.usual))::BIGINT
                      ELSE t.views END AS views
          FROM top_checked t LEFT JOIN usual_mobile u USING (article)
          WHERE NOT t.is_noise AND coalesce(t.mobile_share, 1) >= 0.10)
        SELECT date, article, views, mobile_share, raw_views,
               row_number() OVER (PARTITION BY date ORDER BY views DESC) AS rank
        FROM a""")

    # --- reality: Current events -----------------------------------------
    ev = parse_all()
    t = pa.table({"event_id": list(range(len(ev))), **{k: [e[k] for e in ev] for k in
                  ["date", "category", "theme", "story", "text", "articles", "n_sources", "deaths", "injured"]}},
                 schema=pa.schema([("event_id", pa.int32()), ("date", pa.string()), ("category", pa.string()),
                                   ("theme", pa.string()), ("story", pa.string()), ("text", pa.string()),
                                   ("articles", pa.list_(pa.string())), ("n_sources", pa.int32()),
                                   ("deaths", pa.int64()), ("injured", pa.int64())]))
    con.register("t_ev", t)
    con.execute("CREATE OR REPLACE TABLE events AS SELECT * REPLACE (date::DATE AS date) FROM t_ev")
    # every article an event touches: its story, its theme and the links in its sentence
    con.execute("""
        CREATE OR REPLACE TABLE event_articles AS
        SELECT DISTINCT event_id, date, unnest(list_distinct(list_concat(articles,
               list_filter([story, theme], lambda x: x IS NOT NULL)))) AS article
        FROM events""")

    # --- attention per story article ---------------------------------------
    sv = []
    for f in (RAW / "story_views").glob("*/*.json"):
        j = json.loads(f.read_text())
        start = date.fromisoformat(j["from"])
        sv += [(j["article"], (start + timedelta(k)).isoformat(), v) for k, v in enumerate(j["v"])]
    t = pa.table({k: [r[i] for r in sv] for i, k in enumerate(["article", "date", "views"])},
                 schema=pa.schema([("article", pa.string()), ("date", pa.string()), ("views", pa.int64())]))
    con.register("t_sv", t)
    con.execute("CREATE OR REPLACE TABLE story_views AS SELECT article, date::DATE AS date, views FROM t_sv")

    # --- attention: Google trending searches -------------------------------
    seen, detail = [], []
    for f in sorted((RAW / "trends").glob("*/*.jsonl*")):
        opener = gzip.open if f.suffix == ".gz" else open
        with opener(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                t = json.loads(line)
                kind = t.get("kind", "detail")  # first snapshots had detail lines only
                if kind == "seen":
                    seen += [(t["fetched_at"], t["geo"], qq) for qq in t["queries"]]
                    continue
                news = t["news"][0] if t["news"] else {}
                detail.append((t["fetched_at"], t["geo"], t["query"], t["approx_traffic"],
                               news.get("title"), news.get("source"), news.get("url")))
                if kind == "detail" and "fetched_at" in t and f.suffix != ".gz":
                    seen.append((t["fetched_at"], t["geo"], t["query"]))
    dcols = ["fetched_at", "geo", "query", "approx_traffic", "news_title", "news_source", "news_url"]
    con.register("t_td", pa.table({k: [r[i] for r in detail] for i, k in enumerate(dcols)},
                                  schema=pa.schema([(k, pa.int64() if k == "approx_traffic" else pa.string()) for k in dcols])))
    con.register("t_ts", pa.table({k: [r[i] for r in seen] for i, k in enumerate(["fetched_at", "geo", "query"])},
                                  schema=pa.schema([(k, pa.string()) for k in ["fetched_at", "geo", "query"]])))
    # one row per (snapshot, country, query), with the latest volume and news known at that time
    con.execute("""
        CREATE OR REPLACE TABLE trends AS
        SELECT s.fetched_at::TIMESTAMPTZ AS fetched_at, s.geo, s.query,
               d.approx_traffic, d.news_title, d.news_source, d.news_url
        FROM (SELECT DISTINCT * FROM t_ts) s
        ASOF LEFT JOIN (SELECT * REPLACE (fetched_at::TIMESTAMPTZ AS fetched_at) FROM t_td) d
          ON d.geo = s.geo AND d.query = s.query AND d.fetched_at <= s.fetched_at::TIMESTAMPTZ""")


def load_domains(con):
    # Wikipedia articles -> domain (latest classification of each article wins)
    ad = {}
    for f in sorted((RAW / "topics").glob("*.jsonl.gz")):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                d, how = classify(r["t"], r.get("d"), r["a"])
                ad[r["a"]] = (d, how, r.get("d"))
    con.register("t_ad", pa.table({"article": list(ad), "domain": [v[0] for v in ad.values()],
                                   "how": [v[1] for v in ad.values()], "description": [v[2] for v in ad.values()]},
                                  schema=pa.schema([(k, pa.string()) for k in ["article", "domain", "how", "description"]])))
    con.execute("CREATE OR REPLACE TABLE article_domain AS SELECT * FROM t_ad")
    auto = json.loads((ROOT / "config" / "automated_articles.json").read_text(encoding="utf-8"))
    con.register("t_auto", pa.table({"article": [k for k in auto if not k.startswith("_")]}, schema=pa.schema([("article", pa.string())])))
    con.execute("CREATE OR REPLACE TABLE automated AS SELECT * FROM t_auto")

    # Data cleaning: adult content is removed from everything the site shows. It is not an event and
    # does not help anyone understand what is happening, so only its size is reported, never titles.
    con.register("t_adult", pa.table({"article": sorted(ADULT_TITLES)}))
    con.execute("""CREATE OR REPLACE TABLE adult_articles AS
                   SELECT article FROM article_domain WHERE domain = 'adult' UNION SELECT article FROM t_adult""")
    con.execute("""
        CREATE OR REPLACE TABLE cleaning AS
        WITH c AS (
          SELECT date, views,
                 CASE WHEN is_noise THEN 'noise'
                      WHEN article IN (SELECT article FROM adult_articles) THEN 'adult'
                      WHEN coalesce(mobile_share, 1) < 0.10 THEN 'bot'
                      WHEN article IN (SELECT article FROM automated) THEN 'automated'
                      ELSE 'kept' END AS step, article
          FROM top_checked)
        SELECT step, count(DISTINCT article) AS articles, sum(views) AS views,
               sum(views) / (SELECT sum(views) FROM c) AS share,
               sum(views) FILTER (WHERE date > (SELECT max(date) FROM c) - 7)
                 / (SELECT sum(views) FROM c WHERE date > (SELECT max(date) FROM c) - 7) AS share_week
        FROM c GROUP BY step""")
    con.execute("""
        CREATE OR REPLACE TABLE top_daily AS
        SELECT date, article, views, mobile_share, raw_views, row_number() OVER (PARTITION BY date ORDER BY views DESC) AS rank
        FROM top_daily WHERE article NOT IN (SELECT article FROM adult_articles)""")
    # views removed as partial automated traffic, reported with the other cleaning steps
    con.execute("""
        INSERT INTO cleaning
        SELECT 'bot_partial', count(DISTINCT article) FILTER (WHERE raw_views > views), sum(raw_views - views),
               sum(raw_views - views) / (SELECT sum(views) FROM top_checked),
               sum(raw_views - views) FILTER (WHERE date > (SELECT max(date) FROM top_daily) - 7)
                 / (SELECT sum(views) FROM top_checked WHERE date > (SELECT max(date) FROM top_checked) - 7)
        FROM top_daily""")

    # YouTube trending charts
    charts, cats, videos = [], [], {}
    for f in sorted((RAW / "youtube").glob("*/*.jsonl.gz")):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                r = json.loads(line)
                if r["kind"] == "video":
                    videos[r["id"]] = (r["title"], r["channel"], r["category"], r["published"])
                elif r["kind"] == "cat":
                    cats += [(r["t"], r["region"], r["category"], *v) for v in r["v"]]
                else:
                    charts += [(r["t"], r["region"], *v) for v in r["v"]]
    ccols = ["t", "region", "video", "rank", "views", "likes", "comments"]
    con.register("t_yc", pa.table({k: [c[i] for c in charts] for i, k in enumerate(ccols)},
                                  schema=pa.schema([("t", pa.string()), ("region", pa.string()), ("video", pa.string()),
                                                    ("rank", pa.int32()), ("views", pa.int64()), ("likes", pa.int64()), ("comments", pa.int64())])))
    con.execute("CREATE OR REPLACE TABLE yt_chart AS SELECT * REPLACE (t::TIMESTAMPTZ AS t) FROM t_yc")
    kcols = ["t", "region", "category", "video", "rank", "views", "likes", "comments"]
    con.register("t_yk", pa.table({k: [c[i] for c in cats] for i, k in enumerate(kcols)},
                                  schema=pa.schema([("t", pa.string()), ("region", pa.string()), ("category", pa.string()), ("video", pa.string()),
                                                    ("rank", pa.int32()), ("views", pa.int64()), ("likes", pa.int64()), ("comments", pa.int64())])))
    con.execute("CREATE OR REPLACE TABLE yt_cat AS SELECT * REPLACE (t::TIMESTAMPTZ AS t) FROM t_yk")
    con.register("t_yv", pa.table({"video": list(videos), "title": [v[0] for v in videos.values()],
                                   "channel": [v[1] for v in videos.values()], "category": [v[2] for v in videos.values()],
                                   "published": [v[3] for v in videos.values()],
                                   "domain": [YOUTUBE_DOMAIN.get(v[2] or "", "other") for v in videos.values()]},
                                  schema=pa.schema([(k, pa.string()) for k in ["video", "title", "channel", "category", "published", "domain"]])))
    con.execute("CREATE OR REPLACE TABLE yt_video AS SELECT * REPLACE (published::TIMESTAMPTZ AS published) FROM t_yv")
    con.register("t_cm", pa.table({"category": list(YOUTUBE_DOMAIN), "domain": list(YOUTUBE_DOMAIN.values())}))
    con.execute("CREATE OR REPLACE TABLE yt_catmap AS SELECT * FROM t_cm")


DOMAIN_SQL = """
-- Wikipedia: every top-1000 view, with its article's domain (NULL until the article is classified).
-- Articles on the reviewed list of suspected automated traffic count as 'automated'.
CREATE OR REPLACE TABLE top_domain AS
SELECT t.date, t.article, t.views, t.rank,
       CASE WHEN t.article IN (SELECT article FROM automated) THEN 'automated' ELSE ad.domain END AS domain,
       CASE WHEN t.article IN (SELECT article FROM automated) THEN 'list' ELSE ad.how END AS how,
       ad.description
FROM top_daily t LEFT JOIN article_domain ad USING (article);

-- Candidates for that list: pairs of articles whose daily views over the last 28 days move almost
-- exactly together at almost the same volume. Exported for review only, never excluded automatically.
CREATE OR REPLACE TABLE lockstep_candidates AS
WITH recent AS (SELECT article, date, views FROM top_daily WHERE date > (SELECT max(date) FROM top_daily) - 28),
     elig AS (SELECT article FROM recent GROUP BY article HAVING count(*) >= 7),
     r AS (SELECT * FROM recent WHERE article IN (SELECT article FROM elig))
SELECT a.article AS a, b.article AS b, round(corr(a.views, b.views), 4) AS correlation,
       round(avg(a.views::DOUBLE / b.views), 3) AS volume_ratio, count(*) AS days
FROM r a JOIN r b ON a.date = b.date AND a.article < b.article
GROUP BY 1, 2 HAVING count(*) >= 7 AND corr(a.views, b.views) > 0.995 AND avg(a.views::DOUBLE / b.views) BETWEEN 0.95 AND 1.05;

-- weekly share of attention per domain, among classified views, plus how much is classified.
-- Adult sites and disambiguation pages are not a domain of attention: left out of the shares.
CREATE OR REPLACE TABLE domain_weekly AS
WITH w AS (
  SELECT date_trunc('week', date)::DATE AS week, domain, sum(views) AS views FROM top_domain
  WHERE domain IS NULL OR domain NOT IN ('adult', 'disambig') GROUP BY ALL
), tot AS (
  SELECT week, sum(views) AS all_views, sum(views) FILTER (WHERE domain IS NOT NULL) AS classified FROM w GROUP BY week
)
SELECT w.week, w.domain, w.views, w.views / tot.classified AS share, tot.classified / tot.all_views AS coverage
FROM w JOIN tot USING (week) WHERE w.domain IS NOT NULL;

-- YouTube heat per domain, from each category's own daily chart: for every (region, category)
-- chart, the median speed of its top videos (views per hour since published); a domain's heat
-- is the sum over its categories and regions. Share = a domain's heat / all heat that day.
CREATE OR REPLACE TABLE yt_heat AS
WITH v AS (
  SELECT k.t::DATE AS date, k.region, k.category, k.video, k.views,
         k.views / greatest(epoch(k.t - y.published) / 3600, 1) AS per_hour
  FROM yt_cat k JOIN yt_video y USING (video)
), chart AS (
  SELECT date, region, category, median(per_hour) AS speed FROM v GROUP BY ALL
), d AS (
  SELECT date, coalesce(m.domain, 'other') AS domain, sum(speed) AS heat
  FROM chart LEFT JOIN yt_catmap m USING (category)
  GROUP BY ALL
)
SELECT *, heat / sum(heat) OVER (PARTITION BY date) AS share FROM d;

-- YouTube: share of trending-chart places per domain, per day (all regions and snapshots together)
CREATE OR REPLACE TABLE yt_domain_daily AS
WITH c AS (SELECT c.t::DATE AS date, coalesce(v.domain, 'other') AS domain FROM yt_chart c LEFT JOIN yt_video v USING (video)),
     g AS (SELECT date, domain, count(*) AS places FROM c GROUP BY date, domain)
SELECT date, domain, places, places / sum(places) OVER (PARTITION BY date) AS share FROM g;
"""


TRANSFORM = """
-- Generic articles (countries, leaders, "United States") are linked in a large share of all event
-- sentences. Being mentioned in passing does not explain why they are hot, so a sentence link counts
-- only for articles linked on fewer than 10% of event days. Being the story or theme always counts.
CREATE OR REPLACE TABLE generic_articles AS
SELECT ea.article FROM event_articles ea JOIN events e USING (event_id)
WHERE ea.article NOT IN (e.story, e.theme) OR e.story IS NULL
GROUP BY ea.article
HAVING count(DISTINCT ea.date) >= 0.10 * (SELECT count(DISTINCT date) FROM events) AND count(DISTINCT ea.date) >= 5;

CREATE OR REPLACE TABLE event_links AS
SELECT ea.* FROM event_articles ea JOIN events e USING (event_id)
WHERE ea.article IN (e.story, e.theme) OR ea.article NOT IN (SELECT article FROM generic_articles);

-- Why is it hot? An article that is hot on day d is linked to events touching it in d-3 .. d.
CREATE OR REPLACE TABLE hot_links AS
SELECT t.date, t.article, t.views, t.rank,
       arg_max(e.text, e.date) AS event_text, arg_max(e.category, e.date) AS event_category,
       arg_max(e.story, e.date) AS event_story, max(e.date) AS event_date, count(DISTINCT e.event_id) AS n_events
FROM top_daily t
LEFT JOIN event_links ea ON ea.article = t.article AND ea.date BETWEEN t.date - 3 AND t.date
LEFT JOIN events e ON e.event_id = ea.event_id
WHERE t.rank <= 100
GROUP BY ALL;

-- Daily headline: what share of the top-100's views is about something recorded as happening?
CREATE OR REPLACE TABLE linked_share AS
SELECT date, coalesce(sum(views) FILTER (WHERE event_text IS NOT NULL), 0)::DOUBLE / sum(views) AS share,
       count(*) FILTER (WHERE event_text IS NOT NULL) AS n_linked
FROM hot_links WHERE date IN (SELECT DISTINCT date FROM events) GROUP BY date;

-- Story-level reality
CREATE OR REPLACE TABLE story_reality AS
SELECT story,
       mode(category) AS category, any_value(theme) AS theme,
       min(date) AS first_date, max(date) AS last_date,
       count(DISTINCT date) AS days_active, count(*) AS n_events,
       sum(n_sources) AS n_sources, max(deaths) AS deaths_max, max(injured) AS injured_max
FROM events WHERE story IS NOT NULL GROUP BY story;

-- Story-level attention (its own article). Only stories whose daily views cover the whole
-- window are scored: a story whose views are not fetched yet must not look ignored.
CREATE OR REPLACE TABLE story_attention AS
WITH span AS (SELECT article, min(date) AS v_from, max(date) AS v_to FROM story_views GROUP BY article),
     covered AS (
       SELECT r.story FROM story_reality r JOIN span s ON s.article = r.story
       WHERE s.v_from <= r.first_date
         AND s.v_to >= least(r.last_date + 30, (SELECT max(x.date) FROM story_views x)) - 1
     )
SELECT r.story,
       sum(v.views) FILTER (WHERE v.date BETWEEN r.first_date AND r.last_date + 30) AS views_window,
       max(v.views) FILTER (WHERE v.date >= r.first_date) AS peak_views,
       arg_max(v.date, v.views) FILTER (WHERE v.date >= r.first_date) AS peak_date,
       avg(v.views) FILTER (WHERE v.date > (SELECT max(x.date) FROM story_views x) - 14) AS recent_avg,
       median(v.views) FILTER (WHERE v.date < r.first_date) AS baseline
FROM story_reality r JOIN story_views v ON v.article = r.story
WHERE r.story IN (SELECT story FROM covered)
GROUP BY r.story;

CREATE OR REPLACE TABLE stories AS
WITH j AS (
  SELECT r.*, a.views_window, a.peak_views, a.peak_date, a.recent_avg, a.baseline
  FROM story_reality r JOIN story_attention a USING (story)
), s AS (
  SELECT *,
    (percent_rank() OVER (ORDER BY days_active) + percent_rank() OVER (ORDER BY n_events)
     + percent_rank() OVER (ORDER BY n_sources) + percent_rank() OVER (ORDER BY coalesce(deaths_max, 0))) / 4 AS impact,
    percent_rank() OVER (ORDER BY coalesce(views_window, 0)) AS attention
  FROM j
)
SELECT *, impact - attention AS gap,
  CASE WHEN impact >= 0.70 AND attention <= 0.30 THEN TRUE ELSE FALSE END AS underestimated,
  CASE
    WHEN coalesce(peak_views, 0) < 5000 THEN 'never_seen'
    WHEN peak_date <= first_date + 7 AND recent_avg < 0.1 * peak_views
         AND last_date >= (SELECT max(x.date) FROM events x) - 14 THEN 'faded_early'
    WHEN peak_date > first_date + 14 THEN 'late'
  END AS pattern
FROM s;

-- Each week's most viewed articles (the long history view)
CREATE OR REPLACE TABLE weekly_top AS
WITH w AS (
  SELECT date_trunc('week', date)::DATE AS week, article, sum(views) AS views, count(*) AS days_in_top
  FROM top_daily GROUP BY 1, 2
)
SELECT * FROM (SELECT *, row_number() OVER (PARTITION BY week ORDER BY views DESC) AS rk FROM w) WHERE rk <= 10;
"""


def q(con, sql):
    cur = con.execute(sql)
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def dump(name, obj):
    (SITE / name).write_text(json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":")), encoding="utf-8")


def export(con):
    SITE.mkdir(parents=True, exist_ok=True)
    (SITE / "top").mkdir(exist_ok=True)

    # full daily top lists, one Parquet file per year (the website queries them with DuckDB-WASM)
    for (y,) in con.execute("SELECT DISTINCT year(date) FROM top_daily ORDER BY 1").fetchall():
        con.execute(f"""COPY (SELECT date, article, views, rank FROM top_daily WHERE year(date) = {y} ORDER BY date, rank)
                        TO '{SITE / "top" / f"{y}.parquet"}' (FORMAT parquet, COMPRESSION zstd)""")

    # every recorded event, one Parquet file per year (the "what happened that day" view)
    (SITE / "events").mkdir(exist_ok=True)
    for (y,) in con.execute("SELECT DISTINCT year(date) FROM events ORDER BY 1").fetchall():
        con.execute(f"""COPY (SELECT date, category, theme, story, text, deaths, injured, n_sources FROM events
                        WHERE year(date) = {y} ORDER BY date, event_id)
                        TO '{SITE / "events" / f"{y}.parquet"}' (FORMAT parquet, COMPRESSION zstd)""")
    # articles held back by the bot check, so the filter can be inspected
    dump("filtered.json", q(con, """SELECT article, count(*) AS days, max(views) AS max_views, round(avg(mobile_share), 3) AS avg_mobile_share
                                    FROM top_checked WHERE NOT is_noise AND mobile_share < 0.10
                                      AND article NOT IN (SELECT article FROM adult_articles)
                                    GROUP BY article ORDER BY days DESC, max_views DESC LIMIT 200"""))
    years = [r[0] for r in con.execute("SELECT DISTINCT year(date) FROM top_daily ORDER BY 1").fetchall()]
    ev_years = [r[0] for r in con.execute("SELECT DISTINCT year(date) FROM events ORDER BY 1").fetchall()]
    dump("manifest.json", {"top_years": years, "event_years": ev_years})

    latest = con.execute("SELECT max(date) FROM top_daily").fetchone()[0]
    now = q(con, f"""
        SELECT h.*, (SELECT list(views ORDER BY date) FROM top_daily t
                     WHERE t.article = h.article AND t.date > h.date - 14) AS last14
        FROM hot_links h WHERE h.date = DATE '{latest}' AND h.rank <= 50 ORDER BY h.rank""")
    trends_latest = q(con, """
        SELECT geo, query, approx_traffic, news_title, news_source, news_url, fetched_at
        FROM trends WHERE fetched_at = (SELECT max(fetched_at) FROM trends)
        ORDER BY approx_traffic DESC NULLS LAST""")
    trends_rising = q(con, """
        SELECT query, list(DISTINCT geo) AS geos, max(approx_traffic) AS max_traffic,
               min(fetched_at) AS first_seen, max(fetched_at) AS last_seen, any_value(news_title) AS news_title
        FROM trends WHERE fetched_at > now() - INTERVAL 7 DAY
        GROUP BY query ORDER BY len(list(DISTINCT geo)) DESC, max_traffic DESC LIMIT 60""")
    share = q(con, "SELECT date, round(share, 4) AS share, n_linked FROM linked_share ORDER BY date")
    dump("now.json", {"date": latest, "hot": now, "trends": trends_latest, "trends_week": trends_rising, "linked_share": share})

    dump("weekly_top.json", q(con, "SELECT week, article, views, days_in_top, rk FROM weekly_top ORDER BY week, rk"))

    stories = q(con, """SELECT story, theme, category, first_date, last_date, days_active, n_events, n_sources,
                        deaths_max, injured_max, views_window, peak_views, peak_date, recent_avg, baseline,
                        round(impact, 3) AS impact, round(attention, 3) AS attention, round(gap, 3) AS gap,
                        underestimated, pattern
                        FROM stories ORDER BY gap DESC""")
    dump("stories.json", stories)

    # timelines + attention curves for the stories the site lets you open
    keep = [s["story"] for s in stories if s["underestimated"] or s["n_events"] >= 3][:400]
    if keep:
        con.execute("CREATE OR REPLACE TEMP TABLE keep AS SELECT unnest(?::TEXT[]) AS story", [keep])
        detail = {}
        for r in q(con, "SELECT story, date, category, text, deaths, injured, n_sources FROM events JOIN keep USING (story) ORDER BY date"):
            detail.setdefault(r.pop("story"), {"events": [], "views": []})["events"].append(r)
        for r in q(con, "SELECT article AS story, list([strftime(date, '%Y-%m-%d'), views::VARCHAR] ORDER BY date) AS v FROM story_views JOIN keep ON keep.story = article GROUP BY 1"):
            detail.setdefault(r["story"], {"events": [], "views": []})["views"] = r["v"]
        dump("story_detail.json", detail)

    export_domains(con, latest)
    print("summary:", build_summary(con, SITE, RAW, latest))

    health = q(con, """
        SELECT 'wikipedia_top' AS source, min(date)::VARCHAR AS first, max(date)::VARCHAR AS last, count(DISTINCT date) AS units, 'days' AS unit FROM raw_top
        UNION ALL SELECT 'current_events', min(date)::VARCHAR, max(date)::VARCHAR, count(DISTINCT date), 'days' FROM events
        UNION ALL SELECT 'story_views', NULL, max(date)::VARCHAR, count(DISTINCT article), 'articles' FROM story_views
        UNION ALL SELECT 'stories_scored', NULL, NULL, (SELECT count(*) FROM stories), 'stories'
        UNION ALL SELECT 'stories_waiting', NULL, NULL, (SELECT count(*) FROM story_reality) - (SELECT count(*) FROM stories), 'stories'
        UNION ALL SELECT 'articles_classified', NULL, NULL, (SELECT count(*) FROM article_domain), 'articles'
        UNION ALL SELECT 'youtube_snapshots', min(t)::VARCHAR, max(t)::VARCHAR, count(DISTINCT t), 'snapshots' FROM yt_chart
        UNION ALL SELECT 'bot_filter_days', min(date)::VARCHAR, max(date)::VARCHAR, count(DISTINCT date), 'days' FROM raw_mobile
        UNION ALL SELECT 'google_trends', min(fetched_at)::VARCHAR, max(fetched_at)::VARCHAR, count(DISTINCT fetched_at), 'snapshots' FROM trends""")
    expected = (date.today() - timedelta(days=1) - date(2015, 7, 1)).days + 1
    dump("health.json", {"built": date.today().isoformat(), "expected_days_since_2015": expected, "sources": health})
    return latest


EXCL = "(" + ", ".join(f"'{e}'" for e in sorted(EXCLUDED)) + ")"


def export_domains(con, latest):
    since = f"DATE '{latest}' - 6"
    week = q(con, f"""
        WITH x AS (SELECT domain, sum(views) AS views FROM top_domain WHERE date > {since} AND domain IS NOT NULL
                   AND domain NOT IN {EXCL} GROUP BY domain)
        SELECT domain, views, views / sum(views) OVER () AS share FROM x ORDER BY views DESC""")
    excluded = q(con, f"""
        SELECT domain, sum(views) / (SELECT sum(views) FROM top_domain WHERE date > {since}) AS share_of_all
        FROM top_domain WHERE date > {since} AND domain IN {EXCL} GROUP BY domain""")
    cov = con.execute(f"SELECT sum(views) FILTER (WHERE domain IS NOT NULL) / sum(views) FROM top_domain WHERE date > {since}").fetchone()[0]
    # same rule as the period summary: an article that is only at its usual level and has no news in
    # the last four weeks is a habit or an evergreen subject, not something happening this week
    top = q(con, f"""
        WITH wk AS (
          SELECT domain, article, sum(views) AS views, any_value(description) AS description, any_value(how) AS how
          FROM top_domain WHERE date > {since} AND domain IS NOT NULL AND domain NOT IN {EXCL} GROUP BY domain, article),
        usual AS (
          SELECT article, sum(views) / 180 * 7 AS usual_week FROM top_daily
          WHERE date BETWEEN {since} - 180 AND {since} - 1 AND article IN (SELECT article FROM wk) GROUP BY article),
        entry AS (SELECT 3 * avg(mn) AS floor FROM (SELECT date, min(views) AS mn FROM top_daily WHERE date > {since} GROUP BY date)),
        news AS (SELECT DISTINCT article FROM event_links WHERE date > {since} - 21),
        s AS (
          SELECT wk.*, wk.views / (coalesce(u.usual_week, 0) + e.floor) AS lift, n.article IS NOT NULL AS has_news
          FROM wk CROSS JOIN entry e LEFT JOIN usual u USING (article) LEFT JOIN news n USING (article))
        SELECT domain, article, views, description, how, round(lift, 1) AS lift, has_news,
               CASE WHEN lift >= 2 THEN 'rising' ELSE 'steady' END AS status
        FROM s WHERE lift >= 2 OR has_news ORDER BY domain, views DESC""")
    # websites and apps need to be rising (news about them is about the company); name lists are out
    kept, per = [], {}
    for r in top:
        if LISTS.match(r["article"]) or (r["status"] == "steady" and is_destination(r["article"], r["description"])):
            continue
        per[r["domain"]] = per.get(r["domain"], 0) + 1
        if per[r["domain"]] <= 6:
            r["rk"] = per[r["domain"]]
            kept.append(r)
    top = kept
    yt_latest = con.execute("SELECT max(t) FROM yt_chart").fetchone()[0]
    yt = {"latest": yt_latest, "share": [], "top": [], "daily": [], "heat": [], "heat_top": [], "heat_date": None,
          "channel_top": []}
    # each domain's own chosen channels (config/channels.json), most viewed long videos of the last 7 days
    from summary import load_videos, in_period
    vids, chans = load_videos(RAW, ROOT / "config" / "channels.json")
    week_v = [v for v in in_period(vids, latest - timedelta(days=6), latest) if (v.get("dur") or 999) >= 60]
    for d in DOMAINS:
        own = sorted((v for v in week_v if chans[v["ch"]].get("domain") == d), key=lambda v: -(v.get("views") or 0))
        yt["channel_top"] += [{"domain": d, "video": v["id"], "title": v["title"], "channel": chans[v["ch"]]["name"],
                               "date": v["date"], "views": v.get("views")} for v in own[:3]]
    hd = con.execute("SELECT max(date) FROM yt_heat").fetchone()[0]
    if hd:
        yt["heat_date"] = hd
        yt["heat"] = q(con, f"SELECT domain, round(heat) AS heat, round(share, 4) AS share FROM yt_heat WHERE date = DATE '{hd}' ORDER BY heat DESC")
        yt["heat_top"] = q(con, f"""
            SELECT * FROM (
              SELECT y.domain, k.video, any_value(y.title) AS title, any_value(y.channel) AS channel, max(k.views) AS views,
                     round(max(k.views / greatest(epoch(k.t - y.published) / 3600, 1))) AS per_hour,
                     row_number() OVER (PARTITION BY y.domain ORDER BY max(k.views / greatest(epoch(k.t - y.published) / 3600, 1)) DESC) AS rk
              FROM yt_cat k JOIN yt_video y USING (video) WHERE k.t::DATE = DATE '{hd}' GROUP BY y.domain, k.video
            ) WHERE rk <= 3 ORDER BY domain, rk""")
    if yt_latest:
        yt["share"] = q(con, """
            WITH g AS (SELECT coalesce(v.domain, 'other') AS domain, count(*) AS places
                       FROM yt_chart c LEFT JOIN yt_video v USING (video) WHERE c.t = (SELECT max(t) FROM yt_chart) GROUP BY 1)
            SELECT domain, places, places / sum(places) OVER () AS share FROM g ORDER BY places DESC""")
        yt["top"] = q(con, """
            SELECT * FROM (
              SELECT coalesce(v.domain, 'other') AS domain, c.video, any_value(v.title) AS title, any_value(v.channel) AS channel,
                     max(c.views) AS views, count(DISTINCT c.region) AS regions,
                     row_number() OVER (PARTITION BY coalesce(v.domain, 'other') ORDER BY count(DISTINCT c.region) DESC, max(c.views) DESC) AS rk
              FROM yt_chart c LEFT JOIN yt_video v USING (video) WHERE c.t = (SELECT max(t) FROM yt_chart)
              GROUP BY 1, 2
            ) WHERE rk <= 3 ORDER BY domain, rk""")
        yt["daily"] = q(con, "SELECT date, domain, round(share, 4) AS share FROM yt_domain_daily ORDER BY date, domain")
    dump("cleaning.json", q(con, "SELECT step, articles, views, round(share, 5) AS share, round(share_week, 5) AS share_week FROM cleaning"))
    dump("lockstep_candidates.json", q(con, "SELECT * FROM lockstep_candidates ORDER BY correlation DESC"))
    dump("domains.json", {
        "order": DOMAINS, "labels": LABELS, "date": latest,
        "week": week, "coverage_week": cov, "excluded": excluded,
        "weekly": q(con, "SELECT week, domain, round(share, 4) AS share, round(coverage, 3) AS coverage FROM domain_weekly ORDER BY week, domain"),
        "top": top, "youtube": yt,
        "method": q(con, "SELECT how, count(*) AS n FROM article_domain GROUP BY how ORDER BY n DESC"),
    })


def main():
    con = duckdb.connect(str(DB))
    con.execute("SET TimeZone = 'UTC'")
    load(con)
    load_domains(con)
    con.execute(TRANSFORM)
    con.execute(DOMAIN_SQL)
    latest = export(con)
    for name, sql in [("top days", "SELECT count(DISTINCT date) FROM raw_top"),
                      ("event days", "SELECT count(DISTINCT date) FROM events"),
                      ("events", "SELECT count(*) FROM events"),
                      ("story articles with views", "SELECT count(DISTINCT article) FROM story_views"),
                      ("stories scored", "SELECT count(*) FROM stories"),
                      ("underestimated", "SELECT count(*) FROM stories WHERE underestimated")]:
        print(f"{name:>26}: {con.execute(sql).fetchone()[0]}")
    print("latest top day:", latest)


if __name__ == "__main__":
    main()
