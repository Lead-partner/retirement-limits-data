#!/usr/bin/env python3
"""Check source URLs; IRS/CME 403 or TLS/connection errors warn after retries."""

from __future__ import annotations

import concurrent.futures
import json
import urllib.error

from source_utils import ROOT, is_bot_protected_host, request


def source_urls(node):
    if isinstance(node, dict):
        for key, value in node.items():
            if key in ("url", "source_url") and isinstance(value, str):
                yield value
            else:
                yield from source_urls(value)
    elif isinstance(node, list):
        for value in node:
            yield from source_urls(value)


def check(url):
    try:
        request(url)
        return "ok", url
    except urllib.error.HTTPError as exc:
        if exc.code == 403 and is_bot_protected_host(url):
            return "warning", f"{url}: bot-protected host; resolution unverified from CI"
        return "error", f"{url}: {exc}"
    except (OSError, urllib.error.URLError) as exc:
        if is_bot_protected_host(url):
            return "warning", f"{url}: bot-protected host; resolution unverified from CI"
        return "error", f"{url}: {exc}"


def main():
    dataset = json.loads((ROOT / "data/dataset.json").read_text())
    urls = sorted(set(source_urls(dataset)))
    counts = {"ok": 0, "warning": 0, "error": 0}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for status, detail in pool.map(check, urls):
            counts[status] += 1
            prefix = {"ok": "OK ", "warning": "::warning::", "error": "::error::"}[status]
            print(prefix + detail)
    print(f"Source URLs: {counts}")
    return int(counts["error"] > 0)


if __name__ == "__main__":
    raise SystemExit(main())
