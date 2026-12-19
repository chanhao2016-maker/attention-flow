"""Snapshot YouTube's trending chart ("mostPopular") and keep the history ourselves.

YouTube only publishes the chart as it is now, and only per region. To get a global
picture we read the chart of a spread of large regions and add them up; the site shows
domains, never countries. Each video's category (chosen by its uploader) gives its domain.

Needs a YouTube Data API v3 key in the environment variable YOUTUBE_API_KEY (a GitHub
Actions secret). Without it the script says so and exits cleanly.
Cost: 1 quota unit per region per run (the free quota is 10,000 units a day).

Output: data/raw/youtube/YYYY/MM-DD.jsonl.gz
  {"kind": "chart", "t", "region", "v": [[video_id, rank, views, likes, comments], ...]}   every run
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


def num(x):
    return int(x) if str(x).isdigit() else None


def main():
    key = os.environ.get("YOUTUBE_API_KEY")
    if not key:
        print("YOUTUBE_API_KEY not set: skipping YouTube")
        return
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    out = RAW / f"{now.year}" / f"{now:%m-%d}.jsonl.gz"
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = set()
    if out.exists():
        with gzip.open(out, "rt", encoding="utf-8") as f:
            seen = {json.loads(l)["id"] for l in f if '"kind": "video"' in l}
    ok = 0
    with gzip.open(out, "at", encoding="utf-8") as f:
        for region in REGIONS:
            params = {"part": "snippet,statistics", "chart": "mostPopular", "regionCode": region,
                      "maxResults": 50, "key": key}
            try:
                r = requests.get(API, params=params, timeout=30)
                r.raise_for_status()
            except requests.RequestException as e:
                # never print the URL: it contains the key
                print(region, "failed:", getattr(e.response, "status_code", type(e).__name__))
                continue
            items = r.json().get("items", [])
            chart = []
            for rank, it in enumerate(items, 1):
                st, sn = it.get("statistics", {}), it.get("snippet", {})
                chart.append([it["id"], rank, num(st.get("viewCount")), num(st.get("likeCount")), num(st.get("commentCount"))])
                if it["id"] not in seen:
                    seen.add(it["id"])
                    f.write(json.dumps({"kind": "video", "id": it["id"], "title": sn.get("title"),
                                        "channel": sn.get("channelTitle"), "category": sn.get("categoryId"),
                                        "published": sn.get("publishedAt")}, ensure_ascii=False) + "\n")
            f.write(json.dumps({"kind": "chart", "t": now.isoformat(timespec="minutes"), "region": region, "v": chart}) + "\n")
            ok += 1
    print(f"{now:%Y-%m-%d %H:%M}Z  YouTube charts from {ok}/{len(REGIONS)} regions -> {out.relative_to(ROOT)}")
    if ok == 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
