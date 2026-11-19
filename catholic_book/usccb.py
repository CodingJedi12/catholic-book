"""Daily Mass readings (NABRE lectionary) from bible.usccb.org."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from .fetch import Fetcher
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


def get_readings(f: Fetcher, d: date) -> MassReadings:
    out = MassReadings()
    page = f.get(URL.format(mmddyy=d.strftime("%m%d%y")))
    if not page:
        return out
    out.title = re.sub(r"\s*\|\s*USCCB\s*$", "", page_title(page))
    blocks = page_blocks(page)

    li = find_index(blocks, r"^lectionary:?\s*\d+")
    if li >= 0:
        out.lectionary = blocks[li].text

    start = -1
    for i, b in enumerate(blocks):
        if b.kind == "h" and SECTION_RX.match(b.text):
            start = i
            break
    if start < 0:
        return out

    current: tuple[str, str, list[Block]] | None = None

    def close():
        if current and current[2]:
            name, cit, body = current
            out.readings.append(Reading(
                name=name, citation=cit, html=render_blocks(body),
                text="\n".join(b.text for b in body)))

    for b in blocks[start:]:
        if STOP_RX.search(b.text):
            break
        if b.kind == "h" and SECTION_RX.match(b.text):
            close()
            current = (b.text, "", [])
            continue
        if current is None or NOISE_RX.match(b.text):
            continue
        name, cit, body = current
        if not cit and not body and CITATION_RX.match(b.text) and len(b.text) < 80:
            current = (name, b.text, body)
            continue
        body.append(b)
    close()
    out.ok = bool(out.readings)
    return out
