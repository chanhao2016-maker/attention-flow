"""Parse raw Current events HTML into one row per event.

Each row: date, category, theme (top story), story (deepest story), text,
articles linked in the sentence, number of news sources, and the deaths /
injuries the sentence reports (when it states a number).
"""
import gzip
import re
from datetime import date
from pathlib import Path
from urllib.parse import unquote

from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw" / "events"

WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())}
WORDS.update({"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
              "dozens": 24, "dozen": 12, "hundreds": 200, "hundred": 100, "thousands": 2000, "thousand": 1000})
NUM = r"(\d[\d,]*|" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")"
# "killing seven people", "kills 12", "at least 30 people are killed", "death toll rises to 1,200", "20 dead"
DEATH_PATTERNS = [
    rf"\bkill(?:s|ing|ed)?\s+(?:at least\s+|more than\s+|over\s+|about\s+|around\s+)?{NUM}\b",
    rf"\b(?:at least\s+|more than\s+|over\s+)?{NUM}\s+(?:people|persons|civilians|soldiers|others|children|migrants|workers|passengers)?\s*(?:are|were|have been|had been)?\s*(?:killed|dead|died)\b",
    rf"\bdeath toll\s+(?:rises|climbs|increases|reaches|surpasses|exceeds)?\s*(?:to\s+)?(?:at least\s+)?{NUM}\b",
    rf"\b{NUM}\s+deaths\b",
]
INJURY_PATTERNS = [
    rf"\b(?:injur(?:es|ing)|wound(?:s|ing))\s+(?:at least\s+|more than\s+)?{NUM}\b",
    rf"\b{NUM}\s+(?:others|people|more)?\s*(?:are|were)?\s*(?:injured|wounded)\b",
]


def to_int(tok):
    tok = tok.lower().replace(",", "")
    return int(tok) if tok.isdigit() else WORDS.get(tok)


def biggest(text, patterns):
    """The largest number the sentence reports for this kind of harm (not a sum:
    sentences often repeat one toll as it rises)."""
    vals = []
    for p in patterns:
        for m in re.finditer(p, text, flags=re.I):
            v = to_int(m.group(1))
            if v is not None and 0 < v < 1_000_000:
                vals.append(v)
    return max(vals) if vals else None


def title_of(a):
    href = a.get("href", "")
    if not href.startswith("/wiki/") or ":" in href[6:]:
        return None
    return unquote(href[6:]).split("#")[0]


def parse_day(day, html):
    soup = BeautifulSoup(html, "lxml")
    content = soup.select_one(".current-events-content")
    if content is None:
        return []
    rows, category = [], None
    for el in content.children:
        if getattr(el, "name", None) in ("p", "div") and el.find("b"):
            category = el.get_text(" ", strip=True)
        elif getattr(el, "name", None) == "ul":
            for li in el.find_all("li"):
                if li.find("ul"):
                    continue  # a story heading, not an event
                # the story path: first link of every ancestor <li>
                path = []
                for anc in reversed(li.find_parents("li")):
                    a = anc.find("a", recursive=False)
                    t = title_of(a) if a else None
                    if t:
                        path.append(t)
                sources = [a for a in li.find_all("a", class_="external")]
                for s in sources:
                    s.extract()
                text = re.sub(r"\s+", " ", li.get_text(" ", strip=True)).replace(" ,", ",").replace(" .", ".").strip()
                if not text:
                    continue
                links = [t for t in (title_of(a) for a in li.find_all("a")) if t]
                rows.append({
                    "date": day.isoformat(),
                    "category": category,
                    "theme": path[0] if path else None,
                    "story": path[-1] if path else None,
                    "text": text,
                    "articles": sorted(set(links)),
                    "n_sources": len(sources),
                    "deaths": biggest(text, DEATH_PATTERNS),
                    "injured": biggest(text, INJURY_PATTERNS),
                })
    return rows


def parse_all():
    out = []
    for f in sorted(RAW.glob("*/*.html.gz")):
        y = int(f.parent.name)
        m, d = map(int, f.name.split(".")[0].split("-"))
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            out.extend(parse_day(date(y, m, d), fh.read()))
    return out


if __name__ == "__main__":
    rows = parse_all()
    print(len(rows), "events")
    for r in rows[:8]:
        print(r["date"], "|", r["category"], "|", r["theme"], ">", r["story"], "| deaths", r["deaths"], "|", r["text"][:110])
