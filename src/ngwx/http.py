"""Paced, cached GET. A cached file is never downloaded twice."""
import time
from pathlib import Path

import requests

_last: dict[str, float] = {}
_session = requests.Session()
_session.headers["User-Agent"] = "Mozilla/5.0 (research client)"


def get(url: str, cache: Path | None = None, pace: float = 1.0, params=None, tries: int = 7) -> bytes:
    if cache is not None and cache.exists():
        return cache.read_bytes()
    host = url.split("/")[2]
    wait = 2.0
    for attempt in range(tries):
        delay = _last.get(host, 0) + pace - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        _last[host] = time.monotonic()
        try:
            r = _session.get(url, params=params, timeout=40)
        except requests.RequestException:
            if attempt == tries - 1:
                raise
        else:
            if r.ok:
                if cache is not None:
                    cache.parent.mkdir(parents=True, exist_ok=True)
                    tmp = cache.with_suffix(cache.suffix + ".tmp")
                    tmp.write_bytes(r.content)
                    tmp.replace(cache)
                return r.content
            if r.status_code != 429 and r.status_code < 500:
                r.raise_for_status()
            wait = max(wait, float(r.headers.get("Retry-After", 0) or 0))
        time.sleep(wait)
        wait = min(wait * 2, 60)
    raise RuntimeError(f"gave up on {url} after {tries} tries")
