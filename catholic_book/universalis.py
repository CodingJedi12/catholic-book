"""Liturgy of the Hours + 'About Today' from universalis.com (US calendar)."""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date

from .fetch import Fetcher
from bs4 import BeautifulSoup

from .htmltools import Block, find_index, norm, page_blocks, render_blocks

BASE = "https://universalis.com/{region}/{ymd}/{page}.htm"

NOISE = re.compile(
    r"preview of universalis|spoken word|donate|tweet|qr code|audio|"
    r"^pages$|^links$|invitatory|get the app|subscribe|click here",
    re.I,
)
HOUR_STOP = re.compile(
    r"^(the )?psalms? and canticles?\b|grail (psalms|translation)|"
    r"^christian art$|^dates$|^local calendars|©|copyright|^about universalis|"
    r"^also available in latin|^you can also view this page",
    re.I,
)
DATE_LINE = re.compile(r"^\w+day \d{1,2} \w+ \d{4}\b", re.I)


def split_celebration(line: str) -> tuple[str, list[str]]:
    """'The Presentation of the BVM on Saturday of week 33 in Ordinary Time'
         -> ('The Presentation of the BVM', [])
       'Monday of week 34 in Ordinary Time or Saint Clement I or Saint Columban'
         -> ('Monday of week 34 in Ordinary Time', ['Saint Clement I', 'Saint Columban'])"""
    line = re.sub(r"\s+on \w+day of (week \d+|the \w+ week).*$", "", line.strip())
    parts = [p.strip() for p in re.split(r"\s+or\s+", line) if p.strip()]
    return (parts[0] if parts else ""), parts[1:]


@dataclass
class Hour:
    title: str
    html: str
    ok: bool = True


@dataclass
class AboutToday:
    celebration: str = ""
    color: str = ""
    description_html: str = ""
    description_text: str = ""
    extra: dict = field(default_factory=dict)


def _url(d: date, page: str, region: str) -> str:
    return BASE.format(region=region, ymd=d.strftime("%Y%m%d"), page=page)


def _celebration_line(blocks: list[Block]) -> str:
    i = find_index(blocks, DATE_LINE.pattern)
    if i >= 0 and i + 1 < len(blocks):
        return blocks[i + 1].text
    return ""


def _celebration_from(blocks: list[Block]) -> str:
    return split_celebration(_celebration_line(blocks))[0]


SECTION_NAME = (
    r"introduction|examination of conscience|hymn|psalm-prayer|psalm prayer|"
    r"psalm \d+(?:\s*\(\d+\))?|canticle(?: of (?:zechariah|simeon|mary))?|gospel canticle|"
    r"scripture reading|short reading|reading|(?:short )?responsory|benedictus|"
    r"nunc dimittis|magnificat|(?:prayers and )?intercessions|the lord'?s prayer|"
    r"our father|concluding prayer|prayer|blessing|dismissal|marian anthem|"
    r"antiphon (?:to|of) the blessed virgin(?: mary)?|invitatory(?: psalm)?"
)
HEADING_LINE = re.compile(
    rf"^(?P<name>{SECTION_NAME})(?:\s*[:\-–—·|]\s*|\s+)?(?P<rest>.*)$", re.I)
CITATION_LINE = re.compile(
    r"^(\d\s?)?[A-Z][A-Za-z]+(\s(of\s)?[A-Z][a-z]+)?\s\d+([:,.\s\d\-–()a-z]{0,30})$")
# Bare words that are only headings when they stand alone on their line.
AMBIGUOUS = re.compile(r"^(reading|prayer|blessing|dismissal)$", re.I)


def _split_heading(text: str) -> tuple[str, str] | None:
    """'Scripture Reading Ephesians 4:29-32' -> ('Scripture Reading', 'Ephesians 4:29-32').
    Returns None if the line isn't a section heading."""
    t = norm(text)
    if not t or len(t) > 90:
        return None
    m = HEADING_LINE.match(t)
    if not m:
        return None
    name, rest = m.group("name"), m.group("rest").strip()
    if AMBIGUOUS.match(name) and rest:
        return None  # e.g. "Prayer of the faithful..." / "Reading the signs..." in body text
    if rest and not (CITATION_LINE.match(rest) or (len(rest) < 70 and not rest.endswith((".", ";", ","))
                                                   and name.lower().startswith(("psalm", "canticle")))):
        return None
    # Normalise capitalisation: "SCRIPTURE READING" / "scripture reading" -> "Scripture Reading"
    if name.isupper() or name.islower():
        name = " ".join(w if w in ("of", "the", "and", "to") else w.capitalize() for w in name.lower().split())
        name = re.sub(r"\(\d+\)", lambda x: x.group(0), name)
    return name, rest


def _heading_block(name: str, sub: str) -> Block:
    h = html.escape(name)
    if sub:
        h += f' <span class="subhead">{html.escape(sub)}</span>'
    return Block("h", h, f"{name} {sub}".strip())


def _promote_headings(blocks: list[Block]) -> list[Block]:
    """Rebuild every section heading in one consistent form, whatever markup the
    site used: its own <p>, a table cell, bold/red spans, the first line of a
    longer block, or name + reference on one line."""
    out: list[Block] = []
    i = 0
    while i < len(blocks):
        b = blocks[i]
        lines = [ln for ln in re.split(r"<br\s*/?>", b.html)]
        first_text = norm(BeautifulSoup(lines[0], "lxml").get_text(" ")) if lines else ""
        hit = _split_heading(first_text)
        if hit:
            name, sub = hit
            rest_html = "<br>".join(lines[1:]).strip()
            rest_text = norm(BeautifulSoup(rest_html, "lxml").get_text(" ")) if rest_html else ""
            # Reference on the following line or in the following block
            if not sub and rest_text:
                first_rest = norm(BeautifulSoup(lines[1], "lxml").get_text(" "))
                if len(first_rest) < 40 and CITATION_LINE.match(first_rest):
                    sub = first_rest
                    rest_html = "<br>".join(lines[2:]).strip()
                    rest_text = norm(BeautifulSoup(rest_html, "lxml").get_text(" ")) if rest_html else ""
            if not sub and not rest_text and i + 1 < len(blocks):
                nxt = blocks[i + 1]
                if len(nxt.text) < 40 and CITATION_LINE.match(nxt.text):
                    sub = nxt.text
                    i += 1
            out.append(_heading_block(name, sub))
            if rest_text:
                out.append(Block("p", rest_html, rest_text))
        else:
            out.append(b)
        i += 1
    return out


def get_hour(f: Fetcher, d: date, which: str, region: str = "usa") -> tuple[Hour, str]:
    """which: 'lauds' (Morning Prayer) or 'compline' (Night Prayer).
    Returns (Hour, celebration line)."""
    title = "Morning Prayer" if which == "lauds" else "Night Prayer"
    page = f.get(_url(d, which, region))
    if not page:
        return Hour(title, "<p><em>Not available.</em></p>", ok=False), ""
    blocks = page_blocks(page)
    celebration = _celebration_from(blocks)

    start = find_index(blocks, r"^introduction$")
    if start < 0:
        start = find_index(blocks, rf"^{title}\b.*\((lauds|compline)\)$")
        start = start + 1 if start >= 0 else 0
    stop = len(blocks)
    for i in range(start + 1, len(blocks)):
        if HOUR_STOP.search(blocks[i].text):
            stop = i
            break
    body = [b for b in blocks[start:stop] if not (len(b.text) < 80 and NOISE.search(b.text))]
    if len(body) < 3:
        return Hour(title, "<p><em>Could not parse this Hour.</em></p>", ok=False), celebration
    return Hour(title, render_blocks(_promote_headings(body))), celebration


WEEKDAY = re.compile(r"\b(of|in) (the )?week\b|\bweekday\b|^(monday|tuesday|wednesday|thursday|"
                     r"friday|saturday|sunday)\b(?!.*\b(saint|st\.?|blessed|our lady)\b)", re.I)
# US civil observances with proper Masses but no saint: pick a saint as on a weekday.
CIVIL = re.compile(r"^(thanksgiving|independence) day\b", re.I)
_TITLES = re.compile(r"\b(saints?|st\.?|sts\.?|blessed|bl\.?|pope|priest|bishop|martyrs?|"
                     r"virgin|abbot|religious|doctor|of the church|and|companions?|his|her)\b", re.I)


def _key_words(name: str) -> set[str]:
    """Distinctive words of a saint/feast name: 'Saint Clement I, Pope, Martyr' -> {'clement'}."""
    base = re.sub(r"\(.*?\)", " ", name.split(",")[0])
    return {w.lower() for w in re.findall(r"[^\W\d_]{3,}", _TITLES.sub(" ", base))}


def _matches(heading: str, name: str) -> bool:
    keys = _key_words(name)
    return bool(keys) and keys <= {w.lower() for w in re.findall(r"[^\W\d_]{3,}", heading)}


def _pick_saint_section(sections, celebration: str, optional: list[str]):
    """Return (heading, blocks, source). source: 'celebration' | 'optional' | 'other' | ''."""
    is_other = lambda h: bool(re.match(r"^other saints?\b", h, re.I))  # noqa: E731
    main = [(h, b) for h, b in sections if not is_other(h)]
    others = [(h, b) for h, b in sections if is_other(h)]

    if celebration and not WEEKDAY.search(celebration) and not CIVIL.search(celebration):
        for h, b in main:
            if _matches(h, celebration):
                return h, b, "celebration"
        if main:  # feast day: its write-up is the main (non-'Other saints') section
            return main[0][0], main[0][1], "celebration"
        return celebration, [], "celebration"
    for name in optional:
        for h, b in sections:
            if _matches(h, name):
                return h, b, "optional"
    if optional:
        return optional[0], [], "optional"  # no write-up: the LLM writes about this saint
    if others:
        h, b = others[0]
        return h, b, "other"
    return "", [], ""


def get_about_today(f: Fetcher, d: date, region: str = "usa") -> AboutToday:
    page = f.get(_url(d, "today", region))
    info = AboutToday()
    if not page:
        return info
    blocks = page_blocks(page)
    full_text = "\n".join(b.text for b in blocks)

    m = re.search(r"liturgical colou?r:?\s*([a-z]+)", full_text, re.I)
    if m:
        info.color = m.group(1).lower()

    line = _celebration_line(blocks)
    info.celebration, info.extra["optional"] = split_celebration(line)

    # Split the write-up area into sections, one per heading.
    meta_i = find_index(blocks, r"psalm week|liturgical colou?r:")
    stop_rx = re.compile(
        r"^about the author|^second reading:|^liturgical colou?r|^mid-?morning|"
        r"^christian art$|^dates$|^local calendars", re.I)
    sections: list[tuple[str, list[Block]]] = []
    for b in blocks[max(meta_i + 1, 0):]:
        if stop_rx.search(b.text):
            break
        if b.kind == "h":
            if re.match(r"^(pages|links)$", b.text, re.I):
                continue
            sections.append((b.text, []))
        elif sections and not (len(b.text) < 80 and NOISE.search(b.text)):
            sections[-1][1].append(b)

    heading, desc, source = _pick_saint_section(sections, info.celebration, info.extra["optional"])
    info.extra["source"] = source
    if heading:
        name = re.sub(r"^other saints?:\s*", "", heading, flags=re.I).strip()
        info.extra["feast_heading"] = name
        # 'Belarus, Poland' — the short region line under an 'Other saints' heading
        if source == "other" and desc and len(desc[0].text) < 60 and not desc[0].text.endswith("."):
            info.extra["region"] = desc[0].text
            desc = desc[1:]
    info.description_html = render_blocks(desc)
    info.description_text = "\n\n".join(b.text for b in desc)
    return info

MASS_SECTION = re.compile(
    r"^(first reading|second reading|third reading|reading [123i]+|responsorial psalm|"
    r"psalm|gospel acclamation|alleluia|acclamation|verse before the gospel|"
    r"sequence|gospel)\b[:\s]*(.*)$", re.I)


def get_mass_readings(f: Fetcher, d: date, region: str = "usa"):
    """Fallback Mass readings from Universalis (used when USCCB blocks us)."""
    from .usccb import MassReadings, Reading

    out = MassReadings()
    page = f.get(_url(d, "mass", region))
    if not page:
        return out
    blocks = page_blocks(page)
    out.title = _celebration_from(blocks)
    current = None

    def close():
        if current and current[2]:
            name, cit, body = current
            out.readings.append(Reading(name=name, citation=cit, html=render_blocks(body),
                                        text="\n".join(b.text for b in body)))

    started = False
    for b in blocks:
        m = MASS_SECTION.match(b.text) if (b.kind == "h" or len(b.text) < 90) else None
        if m and b.kind == "h":
            close()
            started = True
            current = (m.group(1).strip().title().replace("Of", "of"), m.group(2).strip(" ·"), [])
            continue
        if not started:
            continue
        if HOUR_STOP.search(b.text) or re.search(r"^christian art|^about today|^dates$", b.text, re.I):
            break
        if len(b.text) < 80 and NOISE.search(b.text):
            continue
        current[2].append(b)
    close()
    out.ok = bool(out.readings)
    return out
