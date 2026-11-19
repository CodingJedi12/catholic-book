"""Assemble a month of content and render it to a PDF."""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import universalis, usccb
from .fetch import Fetcher
from .htmltools import suspicious_lines
from .reflections import Reflector, to_html

HERE = Path(__file__).parent

COLORS = {
    "white": "#b8912f", "gold": "#b8912f", "green": "#2f6b3a", "violet": "#5b2a7a",
    "purple": "#5b2a7a", "red": "#9e1b1b", "rose": "#c2577f", "black": "#222222",
}


@dataclass
class Day:
    date: date
    celebration: str = ""
    color: str = ""
    lectionary: str = ""
    morning_html: str = ""
    night_html: str = ""
    readings: list = field(default_factory=list)
    gospel_reflection_html: str = ""
    saint_name: str = ""
    saint_label: str = "Saint of the Day"
    saint_region: str = ""
    saint_notes_html: str = ""
    saint_reflection_html: str = ""
    warnings: list = field(default_factory=list)

    @property
    def anchor(self) -> str:
        return f"d{self.date.isoformat()}"

    @property
    def label(self) -> str:
        return self.date.strftime("%A, %B ") + str(self.date.day)

    @property
    def color_hex(self) -> str:
        return COLORS.get(self.color, "#7a6a4f")


def build_day(d: date, f: Fetcher, llm: Reflector, region: str, sections: set[str]) -> Day:
    day = Day(date=d)
    about = universalis.get_about_today(f, d, region)
    day.color = about.color

    celebration_from_hours = ""
    if "morning" in sections:
        hour, celebration_from_hours = universalis.get_hour(f, d, "lauds", region)
        day.morning_html = hour.html
        if not hour.ok:
            day.warnings.append("Morning Prayer")
    if "night" in sections:
        hour, c2 = universalis.get_hour(f, d, "compline", region)
        day.night_html = hour.html
        celebration_from_hours = celebration_from_hours or c2
        if not hour.ok:
            day.warnings.append("Night Prayer")

    mass = None
    if "mass" in sections or "scripture" in sections:
        mass = usccb.get_readings(f, d)
        if not mass.ok:
            alt = universalis.get_mass_readings(f, d, region)
            if alt.ok:
                print("  (Mass readings from Universalis instead of USCCB)")
                mass = alt
        day.lectionary = mass.lectionary
        if "mass" in sections:
            day.readings = [asdict(r) for r in mass.readings]
            if not mass.ok:
                day.warnings.append("Mass readings")

    # Universalis names every day consistently; USCCB is the fallback.
    day.celebration = about.celebration or celebration_from_hours or (mass.title if mass else "")

    if "scripture" in sections and mass:
        gospel = mass.gospel
        if gospel and len(gospel.text) >= 250:
            first = mass.first_reading.text if mass.first_reading else ""
            text = llm.scripture(day.label, gospel.citation, gospel.text, first)
            day.gospel_reflection_html = to_html(text)
        else:
            print("  ! couldn't find the full Gospel text; skipping the Gospel reflection")
            day.warnings.append("Gospel reflection")

    if "saint" in sections:
        source = about.extra.get("source", "")
        day.saint_name = about.extra.get("feast_heading") or ""
        day.saint_notes_html = about.description_html
        if source == "celebration" and not re.search(
                r"\b(saints?|st\.?|blessed|martyrs?)\b", day.saint_name, re.I):
            day.saint_label = "Today's Feast"  # e.g. Christ the King, the Presentation
        if source == "other":
            day.saint_label = "Also Remembered Today"
            day.saint_region = about.extra.get("region", "")
        optional = about.extra.get("optional") or []
        if source == "optional" and not about.description_text:
            text = llm.saint(day.label, day.celebration, "", optional=optional)
        else:
            text = llm.saint(day.label, day.saint_name or day.celebration, about.description_text,
                             optional=[] if source else optional)
        if text and not about.description_text:
            # Model was asked to choose the saint; first line is the name.
            first, _, rest = text.partition("\n")
            if 0 < len(first) < 90 and rest.strip():
                day.saint_name = first.strip(" *#:")
                text = rest
        day.saint_reflection_html = to_html(text)
        if not (day.saint_notes_html or day.saint_reflection_html):
            day.saint_name = ""
    return day


def build_range(start: date, end: date, *, out: Path, cache_dir: Path, llm: Reflector,
                region: str = "usa", page_size: str = "half-letter",
                sections: set[str] | None = None, refresh: bool = False,
                save_html: bool = False, delay: float = 1.0) -> Path:
    sections = sections or {"morning", "mass", "scripture", "saint", "night"}
    f = Fetcher(cache_dir, delay=delay, refresh=refresh)

    built: list[Day] = []
    d = start
    while d <= end:
        print(f"• {d.isoformat()}")
        day = build_day(d, f, llm, region, sections)
        if day.warnings:
            print(f"  ! missing: {', '.join(day.warnings)}")
        built.append(day)
        d += timedelta(days=1)

    snap = cache_dir / "booklets" / f"{start.isoformat()}_{end.isoformat()}.json"
    snap.parent.mkdir(parents=True, exist_ok=True)
    snap.write_text(json.dumps([asdict(x) for x in built], default=str, indent=1))

    check(built)
    return render(built, out, page_size=page_size, save_html=save_html)


def check(days: list[Day]) -> None:
    """Flag leftover website chrome so it can be added to junk_patterns.txt."""
    found = []
    for day in days:
        parts = [day.morning_html, day.night_html, day.saint_notes_html,
                 *(r["html"] for r in day.readings)]
        for frag in parts:
            for line in suspicious_lines(frag):
                found.append((day.date, line))
    if found:
        print("\nCheck these lines; if any is website text, add it to "
              "catholic_book/junk_patterns.txt and re-run:")
        for d, line in found:
            print(f"  {d:%b %d}: {line!r}")


def range_title(start: date, end: date) -> tuple[str, str]:
    """('November 22 – 29', '2026') style heading for the cover."""
    if start.month == end.month:
        main = f"{start:%B} {start.day} – {end.day}"
    else:
        main = f"{start:%B} {start.day} – {end:%B} {end.day}"
    year = str(start.year) if start.year == end.year else f"{start.year}–{end.year}"
    return main, year


def render(days: list[Day], out: Path, *,
           page_size: str = "half-letter", save_html: bool = False) -> Path:
    from weasyprint import HTML

    env = Environment(loader=FileSystemLoader(HERE / "templates"),
                      autoescape=select_autoescape(["html"]))
    size = {"half-letter": "5.5in 8.5in", "letter": "letter", "a5": "A5", "a4": "A4"}[page_size]
    html = env.get_template("book.html").render(
        days=days, title=range_title(days[0].date, days[-1].date)[0],
        year=range_title(days[0].date, days[-1].date)[1],
        page_size=size, css=(HERE / "templates" / "book.css").read_text(),
    )
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if save_html:
        out.with_suffix(".html").write_text(html, encoding="utf-8")
    HTML(string=html, base_url=str(HERE)).write_pdf(out)
    return out
