"""Snapshot YouTube's trending chart ("mostPopular") and keep the history ourselves.

YouTube only publishes the chart as it is now, and only per region. To get a global
picture we read the chart of a spread of large regions and add them up; the site shows
domains, never countries. Each video's category (chosen by its uploader) gives its domain.

Needs a YouTube Data API v3 key in the environment variable YOUTUBE_API_KEY (a GitHub
Actions secret). Without it the script says so and exits cleanly.
Cost: 1 quota unit per region per run (the free quota is 10,000 units a day).

Two kinds of chart:
  overall    the main trending chart, top 50 per region, every run
  category   each category's own chart, top 10 per region, once a day
The overall chart is mostly entertainment by construction, so comparing domains uses the
category charts: how fast the top videos of each category are gathering views.
Cost: 10 units per run, plus about 150 once a day (the free quota is 10,000 a day).

Output: data/raw/youtube/YYYY/MM-DD.jsonl.gz
  {"kind": "chart", "t", "region", "v": [[video_id, rank, views, likes, comments], ...]}
  {"kind": "cat", "t", "region", "category", "v": [...]}                                   once a day
  {"kind": "video", "id", "title", "channel", "category", "published"}                     first time a video is seen that day
"""
import gzip
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "youtube"
API = "https://www.googleapis.com/youtube/v3/videos"
REGIONS = ["US", "IN", "BR", "ID", "MX", "JP", "DE", "GB", "NG", "KR"]
CATEGORIES = ["1", "2", "10", "15", "17", "19", "20", "22", "23", "24", "25", "26", "27", "28", "29"]


def num(x):
    return int(x) if str(x).isdigit() else None


def get_chart(key, region, category=None, n=50):
    params = {"part": "snippet,statistics", "chart": "mostPopular", "regionCode": region, "maxResults": n, "key": key}
    if category:
        params["videoCategoryId"] = category
    try:
        r = requests.get(API, params=params, timeout=30)
    except requests.RequestException as e:
        return None, type(e).__name__
    if r.status_code != 200:
        return None, r.status_code  # never print the URL: it contains the key
    return r.json().get("items", []), None


def main():
    key = os.environ.get("YOUTUBE_API_KEY")
    if not key:
        print("YOUTUBE_API_KEY not set: skipping YouTube")
        return
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    out = RAW / f"{now.year}" / f"{now:%m-%d}.jsonl.gz"
    out.parent.mkdir(parents=True, exist_ok=True)
    seen, have_cats = set(), False
    if out.exists():
        with gzip.open(out, "rt", encoding="utf-8") as f:
            for l in f:
                r = json.loads(l)
                if r["kind"] == "video":
                    seen.add(r["id"])
                have_cats |= r["kind"] == "cat"
    ok = cats = 0
    with gzip.open(out, "at", encoding="utf-8") as f:
        def write(kind, region, items, category=None):
            chart = []
            for rank, it in enumerate(items, 1):
                st, sn = it.get("statistics", {}), it.get("snippet", {})
                chart.append([it["id"], rank, num(st.get("viewCount")), num(st.get("likeCount")), num(st.get("commentCount"))])
                if it["id"] not in seen:
                    seen.add(it["id"])
                    f.write(json.dumps({"kind": "video", "id": it["id"], "title": sn.get("title"),
                                        "channel": sn.get("channelTitle"), "category": sn.get("categoryId"),
                                        "published": sn.get("publishedAt")}, ensure_ascii=False) + "\n")
            row = {"kind": kind, "t": now.isoformat(timespec="minutes"), "region": region, "v": chart}
            if category:
                row["category"] = category
            f.write(json.dumps(row) + "\n")

        for region in REGIONS:
            items, err = get_chart(key, region)
            if items is None:
                print(region, "failed:", err)
                continue
            write("chart", region, items)
            ok += 1
            if not have_cats:  # once a day: every category's own chart
                for c in CATEGORIES:
                    items, err = get_chart(key, region, c, n=10)
                    if items:  # some categories have no chart in some regions (404)
                        write("cat", region, items, c)
                        cats += 1
    print(f"{now:%Y-%m-%d %H:%M}Z  YouTube: overall charts from {ok}/{len(REGIONS)} regions, {cats} category charts -> {out.relative_to(ROOT)}")
    if ok == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
