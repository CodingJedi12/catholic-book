"""HTTP fetching with an on-disk cache and polite rate limiting."""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path

import requests

USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


MOJIBAKE = re.compile(r"[ÃÂÅÄáâ][\u0080-\u00bf\u2018-\u203a\u20ac\u0152-\u0178\u02c6\u02dc]")


def fix_mojibake(text: str) -> str:
    """Undo UTF-8 text that was decoded as Latin-1/cp1252 ('DÅ©ng-Láº¡c' -> 'Dũng-Lạc')."""
    if not MOJIBAKE.search(text):
        return text
    for enc in ("cp1252", "latin-1"):
        try:
            fixed = text.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        if len(MOJIBAKE.findall(fixed)) < len(MOJIBAKE.findall(text)):
            return fixed
    return text


def decode(resp: requests.Response) -> str:
    """Decode a response, preferring UTF-8 when the server doesn't say."""
    declared = "charset" in (resp.headers.get("content-type") or "").lower()
    if declared and resp.encoding:
        return fix_mojibake(resp.text)
    try:
        return resp.content.decode("utf-8")
    except UnicodeDecodeError:
        return resp.content.decode(resp.apparent_encoding or "cp1252", errors="replace")


class Fetcher:
    def __init__(self, cache_dir: Path, delay: float = 1.0, refresh: bool = False):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.delay = delay
        self.refresh = refresh
        self._last = 0.0
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Upgrade-Insecure-Requests": "1",
        })

    def _path(self, url: str) -> Path:
        h = hashlib.sha1(url.encode()).hexdigest()[:16]
        return self.cache_dir / "http" / f"{h}.html"

    def get(self, url: str, use_cache: bool = True) -> str | None:
        """Return page HTML, or None if it couldn't be fetched."""
        path = self._path(url)
        if use_cache and path.exists() and not self.refresh:
            return fix_mojibake(path.read_text(encoding="utf-8"))  # repairs older cached pages

        wait = self.delay - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)

        for attempt in range(3):
            try:
                resp = self.session.get(url, timeout=30)
                self._last = time.monotonic()
                if resp.status_code == 403 and attempt == 0:
                    # Bot protection often lets a slower second try through.
                    time.sleep(6)
                    continue
                if 400 <= resp.status_code < 500 and resp.status_code != 429:
                    # 404/410 etc. won't fix themselves — don't retry.
                    print(f"  ! {resp.status_code} for {url}")
                    return None
                resp.raise_for_status()
                text = decode(resp)
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                return text
            except requests.RequestException as exc:
                if attempt == 2:
                    print(f"  ! failed to fetch {url}: {exc}")
                    return None
                time.sleep(2 * (attempt + 1))
        return None
