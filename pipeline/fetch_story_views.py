"""Daily pageviews for every *story* article that appears in Current events.

A story is followed until 30 days after its last event (the window the score uses),
so stories that ended long ago are not asked for again on every run.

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
API = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia/all-access/user/{a}/daily/{s}00/{e}00"
HEADERS = {"User-Agent": os.environ.get("WIKI_USER_AGENT", "attention-flow/0.1 (open-source research project; https://github.com/attention-flow)")}


def path_for(article):
    h = hashlib.sha1(article.encode()).hexdigest()
    return RAW / h[:2] / f"{h}.json"


def get(session, url):
    for attempt in range(8):
        r = session.get(url, headers=HEADERS, timeout=60)
        if r.status_code == 200:
            return r.json()["items"]
        if r.status_code == 404 and "too many" not in r.text.lower():
            return []  # no views recorded (new or deleted page)
        time.sleep(float(r.headers.get("Retry-After") or 5 * 2 ** min(attempt, 4)))
    raise RuntimeError(f"{r.status_code} for {url}")


def update(session, article, first_seen, last_seen, end):
    end = min(end, last_seen + timedelta(days=30))  # the score never looks further than this
    p = path_for(article)
    old = json.loads(p.read_text()) if p.exists() else None
    start = date.fromisoformat(old["from"]) if old else first_seen - timedelta(days=14)
    have = len(old["v"]) if old else 0
    fetch_from = start + timedelta(days=have)
    if fetch_from > end:
        return "fresh"
    items = get(session, API.format(a=quote(article, safe=""), s=f"{fetch_from:%Y%m%d}", e=f"{end:%Y%m%d}"))
    by_day = {i["timestamp"][:8]: i["views"] for i in items}
    n = (end - fetch_from).days + 1
    new = [by_day.get(f"{fetch_from + timedelta(k):%Y%m%d}", 0) for k in range(n)]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"article": article, "from": start.isoformat(), "v": (old["v"] if old else []) + new}))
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
    deadline = time.time() + args.max_minutes * 60
    counts = {}
    with requests.Session() as s:
        for i, (a, d) in enumerate(todo, 1):
            if time.time() > deadline:
                counts["deferred"] = len(todo) - i + 1
                break
            try:
                st = update(s, a, d, last_seen[a], end)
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
