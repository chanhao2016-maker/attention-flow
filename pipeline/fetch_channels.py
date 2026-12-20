"""Read the uploads of a chosen list of YouTube channels (config/channels.json).

These are channels that explain or report what happened. Their titles, descriptions and
chapter lists are matched to the period summaries by name, so each thing in a summary can
list the videos that talk about it. Transcripts are not used: YouTube's API only lets a
channel's owner download its captions.

Needs YOUTUBE_API_KEY (a GitHub Actions secret); without it the script skips cleanly.
Cost: 1 quota unit per page of 50 uploads, plus 1 unit per 50 new videos for their view
counts and length. New uploads cost about 1 unit per channel per run; going back in time
(--since) is spread over runs by --max-pages.

Output: data/raw/channel_videos/YYYY/MM.jsonl.gz, by the month the video was published
  {"id", "ch", "t": published (UTC), "title", "desc": first 2,500 characters, "dur": seconds,
   "views", "likes", "seen": date the counts were read}
State:  data/raw/channel_state.json  {channel_id: {"token": next page going back, "done", "started"}}
"""
import argparse
import gzip
import json
import os
import re
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "channel_videos"
STATE = ROOT / "data" / "raw" / "channel_state.json"
CONFIG = ROOT / "config" / "channels.json"
API = "https://www.googleapis.com/youtube/v3/"


class Quota(Exception):
    pass


def call(key, endpoint, **params):
    params["key"] = key
    for attempt in range(3):
        try:
            r = requests.get(API + endpoint, params=params, timeout=30)
        except requests.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            return r.json()
        reason = ""
        try:
            reason = r.json()["error"]["errors"][0]["reason"]
        except Exception:
            pass
        if r.status_code == 403 and "quota" in reason.lower():
            raise Quota(reason)
        if r.status_code in (400, 404):
            return {"error": r.status_code, "reason": reason}   # never print the URL: it holds the key
        time.sleep(2 ** attempt)
    return {"error": "retries"}


def iso_seconds(d):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", d or "")
    if not m:
        return None
    dd, h, mi, s = (int(x or 0) for x in m.groups())
    return ((dd * 24 + h) * 60 + mi) * 60 + s


def known_ids():
    ids = set()
    for f in RAW.glob("*/*.jsonl.gz"):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            for line in fh:
                ids.add(json.loads(line)["id"])
    return ids


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2024-01-01", help="go back to videos published on or after this day")
    ap.add_argument("--max-pages", type=int, default=80, help="pages of older uploads to read this run, all channels together")
    args = ap.parse_args()
    key = os.environ.get("YOUTUBE_API_KEY")
    if not key:
        print("YOUTUBE_API_KEY not set: skipping channels")
        return
    channels = json.loads(CONFIG.read_text(encoding="utf-8"))["channels"]
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    known = known_ids()
    since = args.since
    new = []          # playlist items not seen before
    pages_back = 0
    try:
        for ch in channels:
            cid = ch["id"]
            st = state.setdefault(cid, {"token": None, "done": False})
            playlist = "UU" + cid[2:]
            # 1) newest uploads: read pages until a known video shows up
            token, first = None, True
            while True:
                res = call(key, "playlistItems", part="snippet,contentDetails", playlistId=playlist,
                           maxResults=50, **({"pageToken": token} if token else {}))
                if "error" in res:
                    print(f"{ch['name']}: uploads unavailable ({res.get('reason') or res['error']})")
                    break
                items = res.get("items", [])
                fresh = [it for it in items if it["contentDetails"]["videoId"] not in known]
                new += [(cid, it) for it in fresh]
                known.update(it["contentDetails"]["videoId"] for it in fresh)
                if first and st["token"] is None and not st["done"] and not st.get("started"):
                    # first time this channel is read: older pages are left to "going back"
                    st["token"] = res.get("nextPageToken")
                    st["done"], st["started"] = not st["token"], True
                    break
                first = False
                token = res.get("nextPageToken")
                if len(fresh) < len(items) or not token:
                    break
                if items and items[-1]["contentDetails"].get("videoPublishedAt", "9")[:10] < since:
                    break
            # 2) going back in time, a few pages per run
            while not st["done"] and st["token"] and pages_back < args.max_pages:
                res = call(key, "playlistItems", part="snippet,contentDetails", playlistId=playlist,
                           maxResults=50, pageToken=st["token"])
                pages_back += 1
                if "error" in res:      # an expired token: start going back again from the top next run
                    st.update(token=None, done=False, started=False)
                    break
                items = res.get("items", [])
                fresh = [it for it in items if it["contentDetails"]["videoId"] not in known
                         and it["contentDetails"].get("videoPublishedAt", "")[:10] >= since]
                new += [(cid, it) for it in fresh]
                known.update(it["contentDetails"]["videoId"] for it in fresh)
                st["token"] = res.get("nextPageToken")
                oldest = min((it["contentDetails"].get("videoPublishedAt", "9") for it in items), default="0")
                if not st["token"] or oldest[:10] < since:
                    st["done"], st["token"] = True, None
    except Quota as e:
        print(f"quota reached ({e}); keeping what was read")

    # view counts and length for the new videos, 50 per call
    details = {}
    ids = [it["contentDetails"]["videoId"] for _, it in new]
    try:
        for i in range(0, len(ids), 50):
            res = call(key, "videos", part="statistics,contentDetails", id=",".join(ids[i:i + 50]), maxResults=50)
            for v in res.get("items", []):
                details[v["id"]] = v
    except Quota as e:
        print(f"quota reached ({e}) while reading view counts")

    today = datetime.now(timezone.utc).date().isoformat()
    by_month = defaultdict(list)
    for cid, it in new:
        vid = it["contentDetails"]["videoId"]
        sn = it["snippet"]
        t = it["contentDetails"].get("videoPublishedAt") or sn.get("publishedAt")
        if not t or sn.get("title") in ("Private video", "Deleted video"):
            continue
        d = details.get(vid, {})
        stt = d.get("statistics", {})
        by_month[t[:7]].append({
            "id": vid, "ch": cid, "t": t, "title": sn.get("title"), "desc": (sn.get("description") or "")[:2500],
            "dur": iso_seconds(d.get("contentDetails", {}).get("duration")),
            "views": int(stt["viewCount"]) if "viewCount" in stt else None,
            "likes": int(stt["likeCount"]) if "likeCount" in stt else None, "seen": today})
    for ym, rows in by_month.items():
        f = RAW / ym[:4] / f"{ym[5:]}.jsonl.gz"
        f.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(f, "at", encoding="utf-8") as fh:
            for r in sorted(rows, key=lambda r: r["t"]):
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    STATE.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    left = sum(1 for s in state.values() if not s["done"])
    print(f"channels: {len(new)} new videos, {pages_back} pages back, {left} channels still going back to {since}")


if __name__ == "__main__":
    main()
