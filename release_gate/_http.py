"""Shared HTTP client construction.

httpx builds an SSL context (loading the system CA bundle) for every Client by
default. That can cost hundreds of milliseconds on Windows. Build it once and
reuse it so each run's client construction stays fast.
"""

from __future__ import annotations

from functools import lru_cache

import httpx


@lru_cache(maxsize=1)
def _ssl_context():
    return httpx.create_ssl_context()


def make_http_client(timeout_seconds: float) -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(timeout_seconds),
        follow_redirects=False,
        verify=_ssl_context(),
    )
