"""http — a tiny stdlib-urllib JSON client with retry/backoff.

Mirrors kicad-bench's datasheet fetcher: no `requests`/`httpx` dependency. Retries only
transient failures (network errors + 429/5xx); 4xx are returned to the caller to interpret
(e.g. a 401 means bad credentials, a 404 means the MPN wasn't found).
"""
from __future__ import annotations

import json
import ssl
import time
import urllib.error
import urllib.request

_UA = "kicad-parts sourcing/1.0"
_RETRY_STATUS = {429, 500, 502, 503, 504}


class HttpError(RuntimeError):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} for {url}: {body[:300]}")
        self.status = status
        self.body = body


def _ctx() -> ssl.SSLContext:
    return ssl.create_default_context()


def request(method: str, url: str, *, headers: dict | None = None,
            data: bytes | None = None, timeout: int = 30, attempts: int = 3) -> bytes:
    """Return the response body bytes. Retries transient errors with backoff; raises
    HttpError on a non-retryable HTTP status, or the last transport error after `attempts`."""
    hdrs = {"User-Agent": _UA, **(headers or {})}
    req = urllib.request.Request(url, method=method, headers=hdrs, data=data)
    last_exc: Exception | None = None
    for i in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=_ctx()) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")
            if e.code in _RETRY_STATUS and i < attempts - 1:
                time.sleep(1.5 * (i + 1))
                continue
            raise HttpError(e.code, body, url) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_exc = e
            if i < attempts - 1:
                time.sleep(1.0 * (i + 1))
    raise RuntimeError(f"{method} {url} failed after {attempts} attempts: {last_exc}")


def get_json(url: str, *, headers: dict | None = None, timeout: int = 30) -> dict:
    return json.loads(request("GET", url, headers=headers, timeout=timeout) or b"{}")


def post_json(url: str, payload: dict, *, headers: dict | None = None, timeout: int = 30) -> dict:
    body = json.dumps(payload).encode()
    hdrs = {"Content-Type": "application/json", "Accept": "application/json", **(headers or {})}
    return json.loads(request("POST", url, headers=hdrs, data=body, timeout=timeout) or b"{}")


def post_form(url: str, fields: dict, *, headers: dict | None = None, timeout: int = 30) -> dict:
    import urllib.parse
    body = urllib.parse.urlencode(fields).encode()
    hdrs = {"Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json", **(headers or {})}
    return json.loads(request("POST", url, headers=hdrs, data=body, timeout=timeout) or b"{}")
