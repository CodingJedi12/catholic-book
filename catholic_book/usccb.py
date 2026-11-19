"""Daily Mass readings (NABRE lectionary) from bible.usccb.org."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .fetch import Fetcher
from bs4 import BeautifulSoup

from .htmltools import Block, find_index, page_blocks, page_title, render_blocks

URL = "https://bible.usccb.org/bible/readings/{mmddyy}.cfm"

SECTION_RX = re.compile(
    r"^(reading\s*(1|2|3|i{1,3}|one|two)\b.*|first reading.*|second reading.*|"
    r"responsorial psalm.*|alleluia.*|verse before the gospel.*|gospel\b.*|"
    r"sequence.*|epistle.*|reading \d.*|psalm\b.*|"
    r"(at|for) the (vigil|procession).*|procession with palms.*)$",
    re.I,
)
STOP_RX = re.compile(
    r"lectionary for mass for use|confraternity of christian doctrine|^copyright|"
    r"^get the daily readings|^dive into god|^daily readings (in your|by) e-?mail|"
    r"^sign up|^subscribe|^related|^readings for (the )?(previous|next)",
    re.I,
)
NOISE_RX = re.compile(r"^(listen|watch|podcast|audio|video|ver|en español|lecturas.*|"
                      r"daily reflection.*|calendar|print|share)$", re.I)
CITATION_RX = re.compile(r"^(\d\s?)?[A-Z][a-z]{0,6}\.?\s\d+[:,]\s?\d")


@dataclass
class Reading:
    name: str
    citation: str
    html: str
    text: str


@dataclass
class MassReadings:
    title: str = ""
    lectionary: str = ""
    readings: list[Reading] = field(default_factory=list)
    ok: bool = False
    note: str = ""          # e.g. "The following are a selection of the readings that may be chosen…"
    label: str = ""         # option name on multi-Mass days, e.g. "Thanksgiving Day"
    us_specific: bool = False
    # On days with several Masses (Thanksgiving, Christmas, Easter Vigil…), every
    # option in print order; the main one (US-specific if any) is first and its
    # readings are also copied into .readings above.
    options: list["MassReadings"] = field(default_factory=list)

    @property
    def gospel(self) -> Reading | None:
        """The Gospel itself — not the 'Gospel Acclamation' / Alleluia verse."""
        for r in reversed(self.readings):
            n = r.name.lower()
            if n.startswith("gospel") and not re.search(r"acclamation|verse|alleluia", n):
                return r
        return None

    @property
    def first_reading(self) -> Reading | None:
        for r in self.readings:
            if re.match(r"(first reading|reading (1|i)\b|reading$)", r.name.lower()):
                return r
        return None


RSS_URL = "https://bible.usccb.org/readings.rss"
_rss_items: dict[str, tuple[str, str]] | None = None  # mmddyy -> (title, description html)

HEAD_NAMES = (r"reading\s*(?:1|2|3|i{1,3}|one|two)|first reading|second reading|"
              r"responsorial psalm|alleluia|verse before the gospel|gospel|sequence")
HEAD_LINE = re.compile(rf"^(?P<name>{HEAD_NAMES})\b\s*(?P<cit>.*)$", re.I)


def _head(b: Block) -> tuple[str, str] | None:
    """Recognise a section heading, whether it's an <h3>, a bold <p>, or
    'Reading 1 Rv 10:8-11' on one line. Returns (name, citation)."""
    if b.kind != "h" and len(b.text) > 60:
        return None
    if b.kind == "h" and SECTION_RX.match(b.text) and not HEAD_LINE.match(b.text):
        return b.text, ""
    m = HEAD_LINE.match(b.text)
    if not m:
        return None
    cit = m.group("cit").strip(" :–-")
    if cit and not CITATION_RX.match(cit):
        return None  # body text that merely starts with "Gospel..." etc.
    name = m.group("name")
    return (name if b.kind == "h" else name.title()), cit


def parse_readings(html: str, title: str = "") -> MassReadings:
    out = MassReadings(title=title)
    blocks = page_blocks(html)
    li = find_index(blocks, r"^lectionary:?\s*\d+")
    if li >= 0:
        out.lectionary = blocks[li].text

    current: list | None = None  # [name, citation, body]

    def close():
        if current and current[2]:
            name, cit, body = current
            out.readings.append(Reading(name=name, citation=cit, html=render_blocks(body),
                                        text="\n".join(b.text for b in body)))

    for b in blocks:
        if current is None and re.search(r"selection of the readings|may be chosen", b.text, re.I) \
                and len(b.text) < 200:
            out.note = b.text
            continue
        if current is not None and STOP_RX.search(b.text):
            break
        h = _head(b)
        if h:
            close()
            current = [h[0], h[1], []]
            continue
        if current is None or NOISE_RX.match(b.text):
            continue
        if not current[1] and not current[2] and CITATION_RX.match(b.text) and len(b.text) < 80:
            current[1] = b.text
            continue
        current[2].append(b)
    close()
    g = out.gospel
    # Only count it if the Gospel is really there (feeds are sometimes truncated).
    out.ok = bool(g and len(g.text) >= 200)
    return out


def reset_feed() -> None:
    global _rss_items
    _rss_items = None


def _load_rss(f: Fetcher) -> dict:
    global _rss_items
    if _rss_items is not None:
        return _rss_items
    _rss_items = {}
    xml = f.get(RSS_URL, use_cache=False)
    if not xml:
        return _rss_items
    soup = BeautifulSoup(xml, "xml")
    for item in soup.find_all("item"):
        link = item.find("link").get_text(strip=True) if item.find("link") else ""
        m = re.search(r"/readings/(\d{6})\.cfm", link)
        if not m:
            continue
        title = item.find("title").get_text(" ", strip=True) if item.find("title") else ""
        title = re.sub(r"\s+[A-Z][a-z]+ \d{1,2}, \d{4}$", "", title)  # drop trailing date
        enc = item.find("encoded") or item.find("description")
        _rss_items[m.group(1)] = (title, enc.get_text() if enc else "")
    return _rss_items


def _option_links(page: str, code: str) -> list[tuple[str, str, bool]]:
    """Links from a day's page to its Mass options: [(url, label, us_specific)]."""
    soup = BeautifulSoup(page, "lxml")
    found: dict[str, dict] = {}
    for a in soup.find_all("a", href=True):
        m = re.search(rf"/bible/readings/({code}-[A-Za-z0-9_-]+?)(?:\.cfm)?/?(?:[?#].*)?$", a["href"])
        if not m:
            continue
        url = f"https://bible.usccb.org/bible/readings/{m.group(1)}"
        text = " ".join(a.get_text(" ").split())
        info = found.setdefault(url, {"labels": [], "us": False})
        if re.search(r"united states|\bU\.?S\.?A?\b", text, re.I):
            info["us"] = True
        elif text:
            info["labels"].append(text)
    out = []
    for url, info in found.items():
        label = info["labels"][0] if info["labels"] else url.rsplit("-", 1)[-1].replace("_", " ")
        us = info["us"] or bool(re.search(r"thanksgiving", url, re.I))
        out.append((url, label, us))
    return out


def get_readings(f: Fetcher, d: date) -> MassReadings:
    """US Lectionary readings: USCCB RSS feed first, then the readings page.
    Days with several Masses (Thanksgiving, Christmas…) follow the page's links
    to every option."""
    code = d.strftime("%m%d%y")
    item = _load_rss(f).get(code)
    multi = item and (_option_links(item[1], code) or re.search(r"[a-z]-[A-Z]", item[0]))
    if item and not multi:
        out = parse_readings(item[1], item[0])
        if out.ok:
            return out
    page = f.get(URL.format(mmddyy=code))
    if not page:
        return MassReadings()
    title = re.sub(r"\s*\|\s*USCCB\s*$", "", page_title(page))
    out = parse_readings(page, title)
    if out.ok:
        return out

    links = _option_links(page, code)
    if not links:
        return out
    options: list[MassReadings] = []
    for url, label, us in links:
        opt_page = f.get(url)
        if not opt_page:
            return MassReadings()  # one option blocked: retry the whole day later
        opt = parse_readings(opt_page, re.sub(r"\s*\|\s*USCCB\s*$", "", page_title(opt_page)))
        if not opt.ok:
            return MassReadings()
        opt.label, opt.us_specific = label, us
        options.append(opt)
    options.sort(key=lambda o: not o.us_specific)  # US option first, otherwise page order
    main = options[0]
    return MassReadings(title=title, lectionary=out.lectionary or main.lectionary, readings=main.readings,
                        ok=True, note=main.note, label=main.label,
                        us_specific=main.us_specific, options=options)
