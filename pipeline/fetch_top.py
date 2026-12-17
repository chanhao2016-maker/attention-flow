"""Fetch Wikipedia's daily top-1000 most viewed articles (English, all access).

One raw JSON file per day in data/raw/top/YYYY/MM-DD.json.gz. Days already on
disk are skipped, so the same script does the 2015 backfill and the daily update.

    python pipeline/fetch_top.py                      # yesterday and any missing day in the last 7
    python pipeline/fetch_top.py --since 2015-07-01   # backfill everything
"""
import argparse
import gzip
import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "top"
API = "https://wikimedia.org/api/rest_v1/metrics/pageviews/top/en.wikipedia/{access}/{y}/{m:02d}/{d:02d}"
import os
HEADERS = {"User-Agent": os.environ.get("WIKI_USER_AGENT", "attention-flow/0.1 (open-source research project; https://github.com/attention-flow)")}
FIRST_DAY = date(2015, 7, 1)  # the pageviews API starts here


def path_for(day):
    return RAW / f"{day.year}" / f"{day:%m-%d}.json.gz"


DEADLINE = float("inf")  # set in main(); retries never wait past it


def wait(seconds):
    """Sleep, but never past the run's deadline."""
    left = DEADLINE - time.time()
    if left <= 0:
        raise RuntimeError("time budget used up")
    time.sleep(min(seconds, left))


def get_top(day, access, session):
    """Top-1000 list for one day and one access method, or None if not published."""
    url = API.format(access=access, y=day.year, m=day.month, d=day.day)
    for attempt in range(8):
        r = session.get(url, headers=HEADERS, timeout=60)
        if r.status_code == 200:
            return [[a["article"], a["views"]] for a in r.json()["items"][0]["articles"]]
        if r.status_code == 404 and "too many requests" not in r.text.lower():
            return None                    # day not published yet
        # 429, or Wikimedia's throttling page served as a 404: wait as long as asked
        wait(float(r.headers.get("Retry-After") or 5 * 2 ** min(attempt, 4)))
    raise RuntimeError(f"{r.status_code} for {url}")


def needs(day):
    """What is missing for this day: nothing, the mobile list only, or everything."""
    p = path_for(day)
    if not p.exists():
        return "all"
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return None if isinstance(json.load(f), dict) else "mobile"  # old files were a bare list


def fetch(day, session):
    """Save {"all": [[article, views], ...], "mobile": [...]}.

    The mobile-web list is there to catch automated traffic: real readers make up
    a large mobile share; a page read almost only from desktops is usually a bot."""
    need = needs(day)
    if need is None:
        return day, "skip"
    try:
        if need == "all":
            all_ = get_top(day, "all-access", session)
            if all_ is None:
                return day, "missing"
        else:
            with gzip.open(path_for(day), "rt", encoding="utf-8") as f:
                all_ = [[a, v] for a, v, *_ in json.load(f)]
        mobile = get_top(day, "mobile-web", session)
    except RuntimeError as e:
        return day, f"error {e}"
    path_for(day).parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path_for(day), "wt", encoding="utf-8") as f:
        json.dump({"all": all_, "mobile": mobile or []}, f, ensure_ascii=False)
    return day, "ok"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=date.fromisoformat)
    ap.add_argument("--workers", type=int, default=2)
    ap.add_argument("--newest-first", action="store_true")
    ap.add_argument("--max-minutes", type=float, default=330, help="stop before GitHub's 6h job limit")
    args = ap.parse_args()

    end = date.today() - timedelta(days=1)
    start = max(args.since or end - timedelta(days=7), FIRST_DAY)
    days = [start + timedelta(n) for n in range((end - start).days + 1)]

    if args.newest_first:
        days.reverse()
    days = [d for d in days if needs(d) is not None]
    global DEADLINE
    deadline = DEADLINE = time.time() + args.max_minutes * 60

    def job(d):
        if time.time() > deadline:
            return d, "deferred"
        return fetch(d, s)

    counts = {}
    with requests.Session() as s, ThreadPoolExecutor(args.workers) as pool:
        for i, (day, status) in enumerate(pool.map(job, days), 1):
            key = status.split()[0]
            counts[key] = counts.get(key, 0) + 1
            if status.startswith("error"):
                print(day, status, flush=True)
            if i % 200 == 0:
                print(f"{i}/{len(days)} {counts}", flush=True)
    print("done", counts)


if __name__ == "__main__":
    main()
