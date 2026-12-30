"""Paced, cached GET through curl. A cached file is never downloaded twice.

curl is used because eia.gov refuses Python's HTTP clients for its public files.
"""
import subprocess
import time
from pathlib import Path
from urllib.parse import urlencode

_last: dict[str, float] = {}


class HttpError(RuntimeError):
    pass


def _curl(url: str) -> tuple[int, bytes]:
    p = subprocess.run(["curl", "-sSL", "-m", "45", "-w", "\n%{http_code}", url], capture_output=True)
    if p.returncode:
        return 0, p.stderr
    body, _, code = p.stdout.rpartition(b"\n")
    return int(code), body


def get(url: str, cache: Path | None = None, pace: float = 1.0, params=None, tries: int = 60) -> bytes:
    if cache is not None and cache.exists():
        return cache.read_bytes()
    host = url.split("/")[2]
    full = url + ("?" + urlencode(params) if params else "")
    wait = 1.0
    for _ in range(tries):
        delay = _last.get(host, 0) + pace - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        _last[host] = time.monotonic()
        code, body = _curl(full)
        if code == 200:
            if cache is not None:
                cache.parent.mkdir(parents=True, exist_ok=True)
                tmp = cache.with_name(cache.name + ".tmp")
                tmp.write_bytes(body)
                tmp.replace(cache)
            return body
        if code not in (0, 429) and code < 500:
            raise HttpError(f"{code} for {full}: {body[:200]!r}")
        time.sleep(1.0 if code == 429 else wait)      # throttling here clears within seconds
        wait = min(wait * 2, 8)
    raise HttpError(f"gave up on {full} after {tries} tries (last status {code})")
