"""Give every article that reached Wikipedia's daily top 1000 its topics.

Two signals per article, stored once and never asked for again:
  t  Wikimedia's article topic model (Lift Wing, "outlink-topic-model"): ~64 topics with scores
  d  the article's one-line Wikipedia description ("Prime Minister of Israel"), which settles
     the domain when the model only recognises "a biography" or "a place" (see domains.py)
Appended to data/raw/topics/YYYY-MM-DD.jsonl.gz as {"a": article, "t": [[topic, score]], "d": description}.

Most recent and most viewed articles go first, so a short run keeps the present classified
and the backlog since 2015 shrinks run by run.
"""
import argparse
import gzip
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW_TOP = ROOT / "data" / "raw" / "top"
OUT = ROOT / "data" / "raw" / "topics"
WIKI_API = "https://en.wikipedia.org/w/api.php"
API = "https://api.wikimedia.org/service/lw/inference/v1/models/outlink-topic-model:predict"
HEADERS = {"User-Agent": os.environ.get("WIKI_USER_AGENT", "attention-flow/0.1 (open-source research project; https://github.com/attention-flow)"),
           "Content-Type": "application/json"}
DEADLINE = float("inf")


def known():
    done = set()
    for f in OUT.glob("*.jsonl.gz"):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            done.update(json.loads(line)["a"] for line in fh)
    return done


def todo_list(done):
    """Articles still without topics. First the ones the period summaries need (written by build.py,
    newest period first), then every top-list article, newest day first, most viewed first within a day."""
    seen, order = set(done), []
    wanted = RAW_TOP.parent / "topics_wanted.txt.gz"
    if wanted.exists():
        with gzip.open(wanted, "rt", encoding="utf-8") as fh:
            for a in fh.read().split("\n"):
                if a and a not in seen:
                    seen.add(a)
                    order.append(a)
    for f in sorted(RAW_TOP.glob("*/*.json.gz"), reverse=True):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            j = json.load(fh)
        rows = j["all"] if isinstance(j, dict) else [[a, v] for a, v, *_ in j]
        for a, _ in sorted(rows, key=lambda r: -r[1]):
            if a not in seen and ":" not in a and a not in ("Main_Page", "-"):
                seen.add(a)
                order.append(a)
    return order


def classify(session, article):
    body = json.dumps({"page_title": article.replace("_", " "), "lang": "en", "threshold": 0.1})
    for attempt in range(6):
        if time.time() > DEADLINE:
            return None
        try:
            r = session.post(API, data=body, headers=HEADERS, timeout=30)
        except requests.RequestException:
            time.sleep(2 ** attempt)
            continue
        if r.status_code == 200:
            res = r.json().get("prediction", {}).get("results", [])
            return [[x["topic"], round(x["score"], 3)] for x in res]
        if r.status_code in (400, 404):
            return []  # deleted, renamed or not an article: remember it as "no topics"
        time.sleep(min(float(r.headers.get("Retry-After") or 2 ** attempt), max(0, DEADLINE - time.time())))
    return None


def descriptions(session, titles):
    """One request per 50 titles; follows redirects. -> {title: description or None}"""
    params = {"action": "query", "prop": "pageprops", "ppprop": "wikibase-shortdesc", "redirects": 1,
              "titles": "|".join(t.replace("_", " ") for t in titles), "format": "json", "formatversion": 2}
    for attempt in range(6):
        if time.time() > DEADLINE:
            return {}
        try:
            r = session.get(WIKI_API, params=params, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=30)
            if r.status_code == 200:
                break
        except requests.RequestException:
            pass
        time.sleep(min(2 ** attempt, max(0, DEADLINE - time.time())))
    else:
        return {}
    q = r.json().get("query", {})
    step = {m["from"]: m["to"] for kind in ("normalized", "redirects") for m in q.get(kind, [])}
    by_title = {p["title"]: p.get("pageprops", {}).get("wikibase-shortdesc") for p in q.get("pages", [])}
    out = {}
    for t in titles:
        name = t.replace("_", " ")
        for _ in range(3):
            name = step.get(name, name)
        out[t] = by_title.get(name)
    return out


def main():
    global DEADLINE
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-minutes", type=float, default=5)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    DEADLINE = time.time() + args.max_minutes * 60

    todo = todo_list(known())
    print(f"{len(todo)} articles without topics")
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / f"{date.today():%Y-%m-%d}.jsonl.gz"
    n = 0
    with requests.Session() as s, ThreadPoolExecutor(args.workers) as pool, gzip.open(out, "at", encoding="utf-8") as f:
        for start in range(0, len(todo), 200):
            if time.time() > DEADLINE:
                break
            batch = todo[start:start + 200]
            desc = {}
            for k in range(0, len(batch), 50):
                desc.update(descriptions(s, batch[k:k + 50]))
            for a, topics in zip(batch, pool.map(lambda a: classify(s, a), batch)):
                if topics is not None:
                    f.write(json.dumps({"a": a, "t": topics, "d": desc.get(a)}, ensure_ascii=False) + "\n")
                    n += 1
    print(f"classified {n}; {len(todo) - n} left")


if __name__ == "__main__":
    main()
