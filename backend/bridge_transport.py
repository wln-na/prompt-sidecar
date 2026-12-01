"""Shared bridge HTTP transport and CLI failure classification."""

from __future__ import annotations

import json
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, urlopen

from bridges.contracts import BridgeAuthError, BridgeUnavailableError
from model_service import NoRequestRedirect


def retry_sleep(attempt: int) -> None:
    time.sleep(min(0.25 * (2 ** attempt), 2.0))


def request_json_with_retry(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout_seconds: float = 30,
    retry_count: int = 1,
    preserve_http_errors: bool = False,
    allow_redirects: bool = True,
    urlopen_callable: Any = None,
    retry_sleep_callable: Any = None,
) -> dict[str, Any]:
    """HTTP JSON helper with bounded retries and explicit auth failures."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    request_headers = {"Accept": "application/json", **(headers or {})}
    if body is not None:
        request_headers["Content-Type"] = "application/json"
    last_error: Exception | None = None
    for attempt in range(retry_count + 1):
        request = Request(url, data=body, method=method, headers=request_headers)
        try:
            open_url = urlopen_callable or urlopen
            opener = open_url if allow_redirects else build_opener(NoRequestRedirect()).open
            with opener(request, timeout=timeout_seconds) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            if preserve_http_errors:
                raise
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code in {401, 403}:
                raise BridgeAuthError(
                    f"桥接鉴权失败：HTTP {exc.code} {detail}"
                ) from exc
            if exc.code not in {408, 429, 500, 502, 503, 504}:
                raise RuntimeError(
                    f"桥接请求失败：HTTP {exc.code} {detail}"
                ) from exc
            last_error = exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            last_error = exc
        if attempt < retry_count:
            (retry_sleep_callable or retry_sleep)(attempt)
    raise BridgeUnavailableError(f"桥接暂时不可用：{last_error}") from last_error


def classify_cli_failure(prefix: str, detail: str) -> RuntimeError:
    message = detail.strip()[:800] or "unknown error"
    if re.search(
        r"\b(401|403)\b|unauthori[sz]ed|authentication|not logged in|login required",
        message,
        re.I,
    ):
        return BridgeAuthError(f"{prefix}鉴权失败：{message}")
    return RuntimeError(f"{prefix}失败：{message}")
