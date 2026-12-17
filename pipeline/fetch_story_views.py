"""Daily pageviews for every *story* article that appears in Current events.

A story is followed until 30 days after its last event (the window the score uses),
so stories that ended long ago are not asked for again on every run.

Current events often links to a redirect (an old or alternative title). A redirect
has almost no views of its own, so every title is first resolved to the article it
points to (cached in data/raw/redirects.json) and that article's views are used.

The top-1000 list only sees what is already very popular. To measure attention
for the stories that reality produces, including the ignored ones, we ask for
each story article's own daily views, from 14 days before it first appears to
yesterday.

Output: data/raw/story_views/<first letter>/<article>.json  {"from": "YYYY-MM-DD", "v": [..]}
Already-fetched days are kept; only the missing tail is requested.
"""
import argparse
import hashlib
import json
import os
import time
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import quote

import requests

from parse_events import parse_all

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "story_views"
WIKI_API = "https://en.wikipedia.org/w/api.php"
REDIRECTS = ROOT / "data" / "raw" / "redirects.json"
API = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/{a}/daily/{s}00/{e}00"
HEADERS = {"User-Agent": os.environ.get("WIKI_USER_AGENT", "attention-flow/0.1 (open-source research project; https://github.com/attention-flow)")}


def path_for(article):
    h = hashlib.sha1(article.encode()).hexdigest()
    return RAW / h[:2] / f"{h}.json"


DEADLINE = float("inf")  # set in main(); retries never wait past it
CANONICAL = {}           # title -> article it redirects to (None: no such page)


def wait(seconds):
    """Sleep, but never past the run's deadline."""
    left = DEADLINE - time.time()
    if left <= 0:
        raise TimeoutError("time budget used up")
    time.sleep(min(seconds, left))


def get(session, url):
    for attempt in range(8):
        r = session.get(url, headers=HEADERS, timeout=60)
        if r.status_code == 200:
            return r.json()["items"]
        if r.status_code == 404 and "too many" not in r.text.lower():
            return []  # no views recorded (new or deleted page)
        wait(float(r.headers.get("Retry-After") or 5 * 2 ** min(attempt, 4)))
    raise RuntimeError(f"{r.status_code} for {url}")


def resolve(session, titles):
    """Map each title to the article it redirects to (or itself). None = the page does not exist."""
    cache = json.loads(REDIRECTS.read_text()) if REDIRECTS.exists() else {}
    todo = [t for t in titles if t not in cache]
    for i in range(0, len(todo), 50):
        batch = todo[i:i + 50]
        params = {"action": "query", "titles": "|".join(t.replace("_", " ") for t in batch),
                  "redirects": 1, "format": "json", "formatversion": 2}
        for attempt in range(8):
            r = session.get(WIKI_API, params=params, headers=HEADERS, timeout=60)
            if r.status_code == 200:
                break
            wait(float(r.headers.get("Retry-After") or 5 * 2 ** min(attempt, 4)))
        else:
            continue
        q = r.json().get("query", {})
        step, section = {}, set()
        for kind in ("normalized", "redirects"):
            for m in q.get(kind, []):
                step[m["from"]] = m["to"]
                if m.get("tofragment"):
                    section.add(m["from"])
        missing = {p["title"] for p in q.get("pages", []) if p.get("missing")}
        for t in batch:
            name, to_section = t.replace("_", " "), False
            for _ in range(3):  # normalized -> redirect target
                to_section |= name in section
                name = step.get(name, name)
            # a redirect into a section of another article (often a list) means the story has
            # no article of its own, so its attention cannot be measured: marked "#section"
            cache[t] = None if name in missing else ("#section" if to_section else name.replace(" ", "_"))
        REDIRECTS.write_text(json.dumps(cache, ensure_ascii=False, sort_keys=True, indent=0))
    return cache


def update(session, article, first_seen, last_seen, end):
    end = min(end, last_seen + timedelta(days=30))  # the score never looks further than this
    p = path_for(article)
    old = json.loads(p.read_text()) if p.exists() else None
    start = date.fromisoformat(old["from"]) if old else first_seen - timedelta(days=14)
    have = len(old["v"]) if old else 0
    fetch_from = start + timedelta(days=have)
    if fetch_from > end:
        return "fresh"
    target = CANONICAL.get(article, article)
    if target is None:
        return "no_page"
    if target == "#section":
        return "no_own_article"
    items = get(session, API.format(a=quote(target, safe=""), s=f"{fetch_from:%Y%m%d}", e=f"{end:%Y%m%d}"))
    by_day = {i["timestamp"][:8]: i["views"] for i in items}
    n = (end - fetch_from).days + 1
    new = [by_day.get(f"{fetch_from + timedelta(k):%Y%m%d}", 0) for k in range(n)]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"article": article, "target": target, "from": start.isoformat(), "v": (old["v"] if old else []) + new}))
    return "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-minutes", type=float, default=330)
    ap.add_argument("--pause", type=float, default=0.5)
    args = ap.parse_args()

    end = date.today() - timedelta(days=1)
    first_seen, last_seen = {}, {}
    for e in parse_all():
        for a in {e["story"], e["theme"]} - {None}:
            d = date.fromisoformat(e["date"])
            first_seen[a] = min(first_seen.get(a, d), d)
            last_seen[a] = max(last_seen.get(a, d), d)
    # most recently active stories first, so a short run keeps the present up to date
    todo = sorted(first_seen.items(), key=lambda kv: last_seen[kv[0]], reverse=True)
    global DEADLINE
    deadline = DEADLINE = time.time() + args.max_minutes * 60
    counts = {}
    with requests.Session() as s:
        try:
            CANONICAL.update(resolve(s, [a for a, _ in todo]))
        except TimeoutError:
            print("redirect lookup ran out of time; resolved titles are cached for next run")
            CANONICAL.update(json.loads(REDIRECTS.read_text()) if REDIRECTS.exists() else {})
        # a file fetched under the old title (before redirects were resolved) is fetched again
        for a, _ in todo:
            p = path_for(a)
            if p.exists() and CANONICAL.get(a, a) != a and json.loads(p.read_text()).get("target") != CANONICAL.get(a):
                p.unlink()  # fetched under the old title, or now known to have no article of its own
        for i, (a, d) in enumerate(todo, 1):
            if time.time() > deadline:
                counts["deferred"] = len(todo) - i + 1
                break
            try:
                st = update(s, a, d, last_seen[a], end)
            except TimeoutError:
                counts["deferred"] = len(todo) - i + 1
                break
            except Exception as ex:
                st = "error"
                print(a, ex, flush=True)
            counts[st] = counts.get(st, 0) + 1
            if st == "ok":
                time.sleep(args.pause)
            if i % 100 == 0:
                print(f"{i}/{len(todo)} {counts}", flush=True)
    print("done", counts)


if __name__ == "__main__":
    main()
