"""Debug helper: show how a page is flattened into blocks.

  python -m catholic_book.inspect https://universalis.com/usa/20261206/lauds.htm

If a section comes out empty in the PDF, run this on that page to see the
block text the scrapers are matching against.
"""
import sys
from pathlib import Path

from .fetch import Fetcher
from .htmltools import page_blocks

url = sys.argv[1]
html = Fetcher(Path("cache"), delay=0).get(url)
if not html:
    sys.exit("could not fetch")
for i, b in enumerate(page_blocks(html)):
    print(f"{i:4} {b.kind:2} {b.text[:110]}")
