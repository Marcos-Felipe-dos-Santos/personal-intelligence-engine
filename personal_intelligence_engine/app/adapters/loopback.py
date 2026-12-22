"""HTTP to this machine that stays on this machine."""

from __future__ import annotations

import urllib.parse
import urllib.request
from typing import Any

LOCAL_HOSTNAMES = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})

_direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def is_local_url(url: str) -> bool:
    return (urllib.parse.urlparse(url).hostname or "").lower() in LOCAL_HOSTNAMES


def is_cloud_model(name: str) -> bool:
    """Ollama runs models tagged like "x:cloud" or "x:120b-cloud" on its servers, behind the local address."""
    return name.strip().lower().endswith((":cloud", "-cloud"))


def open_url(request: urllib.request.Request, timeout: float) -> Any:
    """Like urlopen, but never through a system proxy for a local address.

    urllib applies HTTP_PROXY to http://127.0.0.1 too, which would hand
    private text to another machine.
    """
    if is_local_url(request.full_url):
        return _direct.open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)
