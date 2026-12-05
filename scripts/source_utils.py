"""HTTP retrieval shared by the source checks (standard library only)."""

from __future__ import annotations

import hashlib
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache" / "sources"
BROWSER_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def is_bot_protected_host(url: str) -> bool:
    host = urllib.parse.urlparse(url).hostname or ""
    return any(host == domain or host.endswith("." + domain)
               for domain in ("irs.gov", "cmegroup.com"))


def request(url: str) -> bytes:
    """GET with redirects and retries, including a browser-like UA on retry."""
    for attempt in range(3):
        ua = "retirement-limits-data source check" if attempt == 0 else BROWSER_UA
        try:
            req = urllib.request.Request(url, headers={"User-Agent": ua})
            with urllib.request.urlopen(req, timeout=30) as response:
                if not 200 <= response.status < 400:
                    raise OSError(f"HTTP {response.status}: {url}")
                return response.read()
        except (urllib.error.URLError, TimeoutError, OSError):
            if attempt == 2:
                raise
            time.sleep(attempt + 1)
    raise AssertionError("unreachable")


def download(url: str, refresh: bool = False) -> Path:
    """Cache successful downloads for at most 24 hours; never cache failures."""
    CACHE.mkdir(parents=True, exist_ok=True)
    suffix = ".pdf" if urllib.parse.urlparse(url).path.endswith(".pdf") else ".html"
    path = CACHE / (hashlib.sha256(url.encode()).hexdigest() + suffix)
    if refresh or not path.exists() or time.time() - path.stat().st_mtime > 86400:
        body = request(url)
        temp = path.with_suffix(".tmp")
        temp.write_bytes(body)
        temp.replace(path)
    return path
