"""Turn messy web pages into a flat list of clean, printable HTML blocks.

The scrapers don't depend on exact CSS class names (which change without
notice). Instead each page is flattened into an ordered list of blocks
(headings, paragraphs, verse lines) and the scrapers slice that list using
text landmarks like "Morning Prayer" or "Gospel".
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass

import warnings

from bs4 import BeautifulSoup, MarkupResemblesLocatorWarning, NavigableString, Tag

warnings.filterwarnings("ignore", category=MarkupResemblesLocatorWarning)

BLOCK_TAGS = {
    "p", "div", "section", "article", "main", "header", "footer", "aside",
    "h1", "h2", "h3", "h4", "h5", "h6", "table", "tbody", "thead", "tr",
    "ul", "ol", "li", "blockquote", "center", "dl", "dt", "dd", "form",
    "figure", "hr", "pre",
}
LEAF_BLOCKS = {"p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "dt", "dd", "pre"}
DROP_TAGS = {
    "script", "style", "noscript", "nav", "img", "svg", "audio", "video",
    "iframe", "button", "input", "select", "form", "link", "meta", "picture",
    "source", "object", "embed",
}
INLINE_KEEP = {"b": "strong", "strong": "strong", "i": "em", "em": "em",
               "sup": "sup", "sub": "sub", "br": "br", "small": "small"}


@dataclass
class Block:
    kind: str      # "h" (heading) | "p" (paragraph) | "table"
    html: str      # sanitized inner HTML
    text: str      # plain text, whitespace-normalized

    def __repr__(self):  # helpful when debugging scrapers
        return f"<{self.kind}: {self.text[:70]!r}>"


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("\xa0", " ")).strip()


def _inline_html(node) -> str:
    """Sanitize inline content: keep bold/italic/line breaks, drop the rest."""
    if isinstance(node, NavigableString):
        if node.__class__.__name__ in ("Comment", "Doctype", "Declaration"):
            return ""
        return html.escape(str(node).replace("\xa0", " "), quote=False)
    if not isinstance(node, Tag) or node.name in DROP_TAGS:
        return ""
    if node.name == "br":
        return "<br>"
    inner = "".join(_inline_html(c) for c in node.children)
    # Red rubrics/italic-styled spans are common in liturgical sites.
    style = (node.get("style") or "").lower()
    classes = " ".join(node.get("class") or []).lower()
    tag = INLINE_KEEP.get(node.name)
    if tag:
        return f"<{tag}>{inner}</{tag}>"
    if "italic" in style:
        return f"<em>{inner}</em>"
    if "bold" in style:
        return f"<strong>{inner}</strong>"
    if "red" in style or "#c00" in style or "#cc0000" in style or classes in ("r", "red", "rubric"):
        return f'<span class="rubric">{inner}</span>'
    return inner


def _clean_inline(s: str) -> str:
    s = re.sub(r"[ \t\r\n]+", " ", s)
    s = re.sub(r"\s*<br>\s*", "<br>", s)
    s = re.sub(r"(<br>){3,}", "<br><br>", s)
    s = re.sub(r"^(<br>)+|(<br>)+$", "", s.strip())
    return s.strip()


def _make_block(kind: str, inner_html: str) -> Block | None:
    inner_html = _clean_inline(inner_html)
    text = norm(BeautifulSoup(inner_html, "lxml").get_text(" "))
    if not text:
        return None
    return Block(kind, inner_html, text)


def _has_block_child(tag: Tag) -> bool:
    return any(isinstance(c, Tag) and c.name in BLOCK_TAGS for c in tag.descendants)


def _table_blocks(table: Tag) -> list[Block]:
    rows = []
    for tr in table.find_all("tr"):
        if tr.find_parent("table") is not table:
            continue
        cells = [_clean_inline(_inline_html(td)) for td in tr.find_all(["td", "th"], recursive=False)]
        cells = [c for c in cells if norm(BeautifulSoup(c, "lxml").get_text())]
        if cells:
            rows.append(cells)
    if not rows:
        return []
    total_text = sum(len(norm(BeautifulSoup(c, "lxml").get_text())) for r in rows for c in r)
    # Short one-row tables are section headers ("Psalm 62 (63) | My soul thirsts...")
    if len(rows) == 1 and total_text < 160:
        cells = rows[0]
        head = cells[0]
        if len(cells) > 1:
            head += ' <span class="subhead">' + " · ".join(cells[1:]) + "</span>"
        b = _make_block("h", head)
        return [b] if b else []
    out = []
    for cells in rows:
        b = _make_block("p", "<br>".join(cells))
        if b:
            out.append(b)
    return out


def flatten(root: Tag) -> list[Block]:
    """Walk the DOM in reading order, emitting one Block per visual block."""
    blocks: list[Block] = []

    def walk(node: Tag):
        if node.name in DROP_TAGS:
            return
        if node.name == "table":
            blocks.extend(_table_blocks(node))
            return
        if node.name in LEAF_BLOCKS or not _has_block_child(node):
            kind = "h" if re.fullmatch(r"h[1-6]", node.name or "") else "p"
            b = _make_block(kind, _inline_html(node))
            if b:
                blocks.append(b)
            return
        # Mixed container: group runs of inline content into synthetic paragraphs.
        run: list = []

        def flush():
            if run:
                b = _make_block("p", "".join(_inline_html(n) for n in run))
                if b:
                    blocks.append(b)
                run.clear()

        for child in node.children:
            if isinstance(child, Tag) and (child.name in BLOCK_TAGS or _has_block_child(child)):
                flush()
                walk(child)
            else:
                run.append(child)
        flush()

    walk(root)
    return blocks


# ----------------------------------------------------------------- junk filter
from pathlib import Path as _Path

MEDIA_HREF = re.compile(
    r"\.(mp3|m4a|mp4|wav|ogg)(\?|$)|podcast|youtube|youtu\.be|vimeo|soundcloud|"
    r"spotify|/audio|/video|/watch|blubrry|apple\.com/.*/podcast", re.I)


def _load_junk() -> re.Pattern:
    pats = []
    for line in (_Path(__file__).parent / "junk_patterns.txt").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            pats.append(f"(?:{line})")
    return re.compile(r"^(?:" + "|".join(pats) + r")$", re.I)


JUNK_LINE = _load_junk()


def is_junk(text: str) -> bool:
    t = norm(text).strip(" .:!?·•|–—-»›>()[]")
    return bool(t) and len(t) < 120 and bool(JUNK_LINE.match(t))


def _strip_media_links(soup: BeautifulSoup) -> None:
    for a in soup.find_all("a"):
        href = a.get("href") or ""
        if MEDIA_HREF.search(href) or is_junk(a.get_text(" ")):
            a.decompose()


def page_blocks(page_html: str) -> list[Block]:
    soup = BeautifulSoup(page_html, "lxml")
    for t in soup.find_all(DROP_TAGS):
        t.decompose()
    _strip_media_links(soup)
    return [b for b in flatten(soup.body or soup) if not is_junk(b.text)]


SUSPECT = re.compile(r"\b(listen|podcast|video|audio|watch|click|tap|download|app|"
                     r"subscribe|play|mp3|website|online|e-?mail)\b", re.I)


def suspicious_lines(html_fragment: str) -> list[str]:
    """Short lines that survived filtering but still look like website chrome."""
    if not html_fragment:
        return []
    soup = BeautifulSoup(html_fragment, "lxml")
    out = []
    for el in soup.find_all(["p", "h3", "h4"]):
        for line in el.get_text("\n").split("\n"):
            t = norm(line)
            if t and len(t) < 50 and SUSPECT.search(t):
                out.append(t)
    return out


def page_title(page_html: str) -> str:
    soup = BeautifulSoup(page_html, "lxml")
    return norm(soup.title.get_text()) if soup.title else ""


def find_index(blocks: list[Block], pattern: str, start: int = 0, kind: str | None = None) -> int:
    rx = re.compile(pattern, re.I)
    for i in range(start, len(blocks)):
        if kind and blocks[i].kind != kind:
            continue
        if rx.search(blocks[i].text):
            return i
    return -1


def render_blocks(blocks: list[Block], heading_tag: str = "h4") -> str:
    out = []
    for b in blocks:
        if b.kind == "h":
            out.append(f"<{heading_tag}>{b.html}</{heading_tag}>")
        else:
            out.append(f"<p>{b.html}</p>")
    return "\n".join(out)
