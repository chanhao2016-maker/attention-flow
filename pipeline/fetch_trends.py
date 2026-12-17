"""Snapshot Google's trending searches (RSS) for several countries.

Google publishes no exact search counts and no history: the feed shows what is
trending right now with an approximate volume ("20,000+"). So we save a snapshot
every hour and build the history ourselves, starting the day this runs.

Output: data/raw/trends/YYYY/MM-DD.jsonl.gz, two kinds of lines:
  {"kind": "seen", "fetched_at", "geo", "queries": [...]}       every snapshot (small)
  {"kind": "detail", "fetched_at", "geo", "query", ...}          only when a query is new today or its volume changed
This keeps a year of hourly snapshots to a few MB.
"""
import gzip
import json
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "trends"
FEED = "https://trends.google.com/trending/rss?geo={geo}"
NS = {"ht": "https://trends.google.com/trending/rss"}
# a spread of large, mostly English-reading countries plus a few others for a global view
GEOS = ["US", "GB", "IN", "CA", "AU", "NG", "ZA", "PH", "SG", "MY", "DE", "FR", "BR", "JP"]


def traffic(text):
    """'20,000+' -> 20000 (a lower bound)."""
    t = (text or "").replace(",", "").replace("+", "").strip()
    return int(t) if t.isdigit() else None


def snapshot(geo, now):
    r = requests.get(FEED.format(geo=geo), timeout=30, headers={"User-Agent": "attention-flow/0.1"})
    r.raise_for_status()
    rows = []
    for item in ET.fromstring(r.content).iter("item"):
        news = [{"title": n.findtext("ht:news_item_title", namespaces=NS),
                 "source": n.findtext("ht:news_item_source", namespaces=NS),
                 "url": n.findtext("ht:news_item_url", namespaces=NS)}
                for n in item.findall("ht:news_item", NS)]
        rows.append({
            "fetched_at": now.isoformat(timespec="minutes"),
            "geo": geo,
            "query": item.findtext("title"),
            "approx_traffic": traffic(item.findtext("ht:approx_traffic", namespaces=NS)),
            "started": item.findtext("pubDate"),
            "news": news[:3],
        })
    return rows


def main():
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    out = RAW / f"{now.year}" / f"{now:%m-%d}.jsonl.gz"
    out.parent.mkdir(parents=True, exist_ok=True)
    known = {}  # (geo, query) -> last volume written today
    if out.exists():
        with gzip.open(out, "rt", encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r["kind"] == "detail":
                    known[(r["geo"], r["query"])] = r["approx_traffic"]
    total = new = 0
    with gzip.open(out, "at", encoding="utf-8") as f:  # gzip members can be appended
        for geo in GEOS:
            try:
                rows = snapshot(geo, now)
            except Exception as e:  # one country failing must not stop the others
                print(geo, "failed:", e)
                continue
            f.write(json.dumps({"kind": "seen", "fetched_at": rows[0]["fetched_at"] if rows else now.isoformat(timespec="minutes"),
                                "geo": geo, "queries": [r["query"] for r in rows]}, ensure_ascii=False) + "\n")
            for r in rows:
                if known.get((geo, r["query"]), -1) != r["approx_traffic"]:
                    f.write(json.dumps({"kind": "detail", **r}, ensure_ascii=False) + "\n")
                    new += 1
            total += len(rows)
            time.sleep(1)
    print(f"{now:%Y-%m-%d %H:%M}Z  {total} trends from {len(GEOS)} countries, {new} new/changed -> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
