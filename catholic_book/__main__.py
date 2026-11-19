"""Build an 8-day Catholic prayer booklet (PDF).

Universalis's free website serves yesterday through one week ahead, so a
booklet covers at most today .. today+7.

Examples:
  python -m catholic_book                      # today through a week from today
  python -m catholic_book --start 2026-11-22   # start later in the window
  python -m catholic_book --llm claude-code     # Opus via your Claude subscription
  python -m catholic_book --llm anthropic --size letter
  python -m catholic_book --days 3 --skip night
"""
from __future__ import annotations

import argparse
import os
import platform
import sys
from datetime import date, timedelta
from pathlib import Path

from .builder import build_range
from .reflections import Reflector

ALL_SECTIONS = ["morning", "mass", "scripture", "saint", "night"]
WINDOW_AHEAD = 7  # Universalis free site: yesterday .. today+7


def _ensure_pdf_libs() -> None:
    """WeasyPrint needs Pango. On macOS, Homebrew installs it where Anaconda/
    python.org Pythons don't look, so point dyld there (re-launching once)."""
    if platform.system() == "Darwin" and not os.environ.get("_CB_DYLD_SET"):
        brew_lib = next((p for p in ("/opt/homebrew/lib", "/usr/local/lib")
                         if os.path.exists(os.path.join(p, "libpango-1.0.0.dylib"))
                         or os.path.exists(os.path.join(p, "libpango-1.0.dylib"))), None)
        if brew_lib:
            env = dict(os.environ, _CB_DYLD_SET="1")
            cur = env.get("DYLD_FALLBACK_LIBRARY_PATH", "")
            env["DYLD_FALLBACK_LIBRARY_PATH"] = brew_lib + (":" + cur if cur else "")
            os.execve(sys.executable, [sys.executable, "-m", "catholic_book", *sys.argv[1:]], env)
    try:
        import weasyprint  # noqa: F401
    except OSError:
        hint = ("brew install pango" if platform.system() == "Darwin"
                else "sudo apt install libpango-1.0-0 libpangoft2-1.0-0")
        sys.exit(f"PDF engine can't find the Pango library. Install it with:\n    {hint}\n"
                 "then run this again.")


def main() -> None:
    _ensure_pdf_libs()
    p = argparse.ArgumentParser(prog="catholic_book", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--start", type=date.fromisoformat, default=None,
                   help="first day, YYYY-MM-DD (default: today)")
    p.add_argument("--days", type=int, default=8, help="number of days (default/max: 8)")
    p.add_argument("-o", "--out", help="output PDF path (default: books/<start>_to_<end>.pdf)")
    p.add_argument("--llm", choices=["claude-code", "ollama", "anthropic", "none"], default="ollama",
                   help="who writes the reflections: claude-code (your Claude subscription), "
                        "ollama (local), anthropic (API key), none. Default: ollama")
    p.add_argument("--model", help="model (defaults: opus / llama3.1:8b / claude-sonnet-5-5)")
    p.add_argument("--ollama-url", default="http://localhost:11434")
    p.add_argument("--size", choices=["half-letter", "letter", "a5", "a4"], default="half-letter")
    p.add_argument("--region", default="usa",
                   help="Universalis calendar region path, e.g. usa (default) or a diocese slug")
    p.add_argument("--skip", nargs="*", default=[], choices=ALL_SECTIONS,
                   help="sections to leave out")
    p.add_argument("--cache", default="cache", help="cache directory (default: ./cache)")
    p.add_argument("--refresh", action="store_true", help="re-download pages instead of using cache")
    p.add_argument("--delay", type=float, default=1.0, help="seconds between requests")
    p.add_argument("--max-wait", type=float, default=None, metavar="MINUTES",
                   help="give up retrying USCCB after this many minutes (default: keep trying)")
    p.add_argument("--html", action="store_true", help="also save the intermediate HTML")
    a = p.parse_args()

    today = date.today()
    first_ok, last_ok = today - timedelta(days=1), today + timedelta(days=WINDOW_AHEAD)
    start = a.start or today
    if not (first_ok <= start <= last_ok):
        p.error(f"--start must be between {first_ok} and {last_ok} "
                "(the free Universalis site only serves that window)")
    end = start + timedelta(days=max(1, a.days) - 1)
    if end > last_ok:
        print(f"(Universalis only goes through {last_ok}; ending the booklet there)")
        end = last_ok

    out = Path(a.out or f"books/{start.isoformat()}_to_{end.isoformat()}.pdf")
    sections = set(ALL_SECTIONS) - set(a.skip)
    llm = Reflector(a.llm, a.model, Path(a.cache), ollama_url=a.ollama_url)
    if not llm.enabled:
        print("(reflections disabled: --llm none)")

    try:
        path = build_range(start, end, out=out, cache_dir=Path(a.cache), llm=llm,
                           region=a.region, page_size=a.size, sections=sections,
                           refresh=a.refresh, save_html=a.html, delay=a.delay,
                           max_wait_minutes=a.max_wait)
    except KeyboardInterrupt:
        sys.exit("\nStopped. Everything fetched so far is saved — run the same command to continue.")
    print(f"\n✓ wrote {path}")


if __name__ == "__main__":
    main()
