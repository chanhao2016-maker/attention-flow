"""Fetch Wikipedia's "Current events" portal: what actually happened each day.

Editors write one page per day. Every event is a sentence with news sources,
filed under a category and a story, e.g.
    Armed conflicts and attacks > Russo-Ukrainian war > Kyiv strikes > "A Russian ballistic missile strikes Kyiv ..."

Raw HTML is kept in data/raw/events/YYYY/MM-DD.html.gz; parse_events.py turns it into rows.

    python pipeline/fetch_events.py                       # last 7 days
    python pipeline/fetch_events.py --since 2015-07-01    # backfill
"""
import argparse
import gzip
import os
import time
from datetime import date, timedelta
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "events"
API = "https://en.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": os.environ.get("WIKI_USER_AGENT", "attention-flow/0.1 (open-source research project; https://github.com/attention-flow)")}


def path_for(day):
    return RAW / f"{day.year}" / f"{day:%m-%d}.html.gz"


DEADLINE = float("inf")  # set in main(); retries never wait past it


def wait(seconds):
    """Sleep, but never past the run's deadline."""
    left = DEADLINE - time.time()
    if left <= 0:
        raise TimeoutError("time budget used up")
    time.sleep(min(seconds, left))


def fetch(day, session):
    title = f"Portal:Current_events/{day.year}_{day:%B}_{day.day}"
    params = {"action": "parse", "page": title, "prop": "text", "format": "json", "formatversion": 2, "maxlag": 5}
    for attempt in range(8):
        r = session.get(API, params=params, headers=HEADERS, timeout=60)
        if r.status_code == 200:
            j = r.json()
            if "error" in j:
                if j["error"].get("code") == "missingtitle":
                    return "missing"
                wait(5 * 2 ** min(attempt, 4))
                continue
            path_for(day).parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(path_for(day), "wt", encoding="utf-8") as f:
                f.write(j["parse"]["text"])
            return "ok"
        wait(float(r.headers.get("Retry-After") or 5 * 2 ** min(attempt, 4)))
    return f"error {r.status_code}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=date.fromisoformat)
    ap.add_argument("--max-minutes", type=float, default=330)
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between requests (be polite)")
    args = ap.parse_args()

    end = date.today() - timedelta(days=1)
    start = max(args.since or end - timedelta(days=7), date(2015, 7, 1))
    days = [start + timedelta(n) for n in range((end - start).days + 1)][::-1]  # newest first
    # always refresh the last 3 days: editors keep adding events after the day ends
    days = [d for d in days if not path_for(d).exists() or (end - d).days < 3]
    global DEADLINE
    deadline = DEADLINE = time.time() + args.max_minutes * 60

    counts = {}
    with requests.Session() as s:
        for i, d in enumerate(days, 1):
            if time.time() > deadline:
                counts["deferred"] = len(days) - i + 1
                break
            try:
                status = fetch(d, s)
            except TimeoutError:
                counts["deferred"] = len(days) - i + 1
                break
            counts[status.split()[0]] = counts.get(status.split()[0], 0) + 1
            if status.startswith("error"):
                print(d, status, flush=True)
            if i % 100 == 0:
                print(f"{i}/{len(days)} {counts}", flush=True)
            time.sleep(args.pause)
    print("done", counts)


if __name__ == "__main__":
    main()
