"""Chinese names for the articles the period summaries show, so Chinese videos can be matched.

A Chinese video says 奥特曼, not Sam Altman. For each article in data/raw/names_wanted.txt.gz
(written by build.py) this reads its Wikidata item and that item's Chinese labels and aliases
in every Chinese variant (zh, zh-hans, zh-hant, zh-cn, zh-tw, zh-hk). build.py adds simplified
and traditional forms of each.

Output: data/raw/names.jsonl.gz, appended  {"a": article, "q": Wikidata id or null, "zh": [names]}
Cost: one Wikipedia request and one Wikidata request per 50 articles.
"""
import argparse
import gzip
import json
import os
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
OUT = RAW / "names.jsonl.gz"
WANTED = RAW / "names_wanted.txt.gz"
WIKI_API = "https://en.wikipedia.org/w/api.php"
WD_API = "https://www.wikidata.org/w/api.php"
UA = {"User-Agent": os.environ.get("WIKI_USER_AGENT", "attention-flow/0.1 (open-source research project; https://github.com/attention-flow)")}
LANGS = "zh|zh-hans|zh-hant|zh-cn|zh-tw|zh-hk|zh-sg|zh-my"
DEADLINE = 0.0


def get(session, url, params):
    for attempt in range(6):
        if time.time() > DEADLINE:
            return None
        try:
            r = session.get(url, params=params, headers=UA, timeout=30)
            if r.status_code == 200:
                return r.json()
            wait = float(r.headers.get("Retry-After", 2 ** attempt))
        except (requests.RequestException, ValueError):
            wait = 2 ** attempt
        time.sleep(min(wait, 60, max(0, DEADLINE - time.time())))
    return None


def items(session, titles):
    """{article: Wikidata id}, following redirects."""
    j = get(session, WIKI_API, {"action": "query", "prop": "pageprops", "ppprop": "wikibase_item", "redirects": 1,
                                "titles": "|".join(t.replace("_", " ") for t in titles),
                                "format": "json", "formatversion": 2})
    if j is None:
        return None
    q = j.get("query", {})
    step = {m["from"]: m["to"] for kind in ("normalized", "redirects") for m in q.get(kind, [])}
    by_title = {p["title"]: p.get("pageprops", {}).get("wikibase_item") for p in q.get("pages", [])}
    out = {}
    for t in titles:
        name = t.replace("_", " ")
        for _ in range(3):
            name = step.get(name, name)
        out[t] = by_title.get(name)
    return out


def names(session, qids):
    j = get(session, WD_API, {"action": "wbgetentities", "ids": "|".join(qids), "props": "labels|aliases",
                              "languages": LANGS, "format": "json"})
    if j is None:
        return None
    out = {}
    for qid, e in j.get("entities", {}).items():
        vals = [l["value"] for l in e.get("labels", {}).values()]
        vals += [a["value"] for al in e.get("aliases", {}).values() for a in al]
        out[qid] = sorted(set(vals))
    return out


def main():
    global DEADLINE
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-minutes", type=float, default=3)
    args = ap.parse_args()
    DEADLINE = time.time() + args.max_minutes * 60
    if not WANTED.exists():
        print("no names wanted yet (build.py writes the list)")
        return
    done = set()
    if OUT.exists():
        with gzip.open(OUT, "rt", encoding="utf-8") as f:
            done = {json.loads(l)["a"] for l in f}
    with gzip.open(WANTED, "rt", encoding="utf-8") as f:
        todo = [a for a in f.read().split("\n") if a and a not in done]
    n = 0
    with requests.Session() as s, gzip.open(OUT, "at", encoding="utf-8") as f:
        for i in range(0, len(todo), 50):
            batch = todo[i:i + 50]
            ids = items(s, batch)
            if ids is None:
                break
            qids = sorted({q for q in ids.values() if q})
            zh = names(s, qids) if qids else {}
            if zh is None:
                break
            for a in batch:
                q = ids.get(a)
                f.write(json.dumps({"a": a, "q": q, "zh": zh.get(q, [])}, ensure_ascii=False) + "\n")
                n += 1
    print(f"names: {n} articles done, {len(todo) - n} left")


if __name__ == "__main__":
    main()
