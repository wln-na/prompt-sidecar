"""Model configuration and HTTP calls with explicit, instance-local dependencies.

The composition root supplies a fresh configuration reader, an environment mapping,
and an opener factory (normally urllib.request.build_opener). The factory must
install the supplied NoRequestRedirect handler. No application module is imported.

Compatibility wrappers may supply runtime=load_runtime_config(...) to the two
HTTP methods. An explicit runtime bypasses configuration resolution entirely.
"""

from __future__ import annotations

import json
import tomllib
import time
from collections.abc import Callable, Iterator, Mapping
from http.client import HTTPException
from pathlib import Path
from typing import Any, ContextManager, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request

from bridges import BridgeAuthError
from draft_analysis import DRAFT_ANALYSIS_CONTRACT_VERSION
from request_errors import RequestError


DEFAULT_POLISH_PROVIDER = "openai"
DEFAULT_POLISH_MODEL = "gpt-5.2"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
MAX_OUTPUT_TOKENS = 1_600
DRAFT_ANALYSIS_OUTPUT_TOKENS = 2_800
PLAN_ANALYSIS_OUTPUT_TOKENS = 8_000
PLAN_ANALYSIS_CONTRACT_VERSION = "PLAN_ANALYSIS_CONTRACT_V1"
MODEL_TIMEOUT_SECONDS = 90
MODEL_STREAM_IDLE_TIMEOUT_SECONDS = 180
MODEL_STREAM_TOTAL_TIMEOUT_SECONDS = 300
MODEL_LIST_TIMEOUT_SECONDS = 10
MODEL_ERROR_DETAIL_CHARS = 800


class HttpResponse(Protocol):
    def read(self) -> bytes:
        ...

    def __iter__(self) -> Iterator[bytes]:
        ...


class HttpOpener(Protocol):
    def open(self, request: Request, *, timeout: float) -> ContextManager[HttpResponse]:
        ...


class NoRequestRedirect(HTTPRedirectHandler):
    def redirect_request(
        self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str,
    ) -> None:
        raise RequestError("redirect_rejected", "请求不允许重定向", 502)


def load_codex_config(config_path: Path) -> dict[str, Any]:
    """Read one explicit TOML path on every call; a missing file means defaults."""
    if not config_path.exists():
        return {}
    return tomllib.loads(config_path.read_text(encoding="utf-8"))


def normalize_provider_models(data: Any) -> list[dict[str, str]]:
    if isinstance(data, dict):
        items = data.get("data", data.get("models", []))
    else:
        items = data
    if not isinstance(items, list):
        return []
    models: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in items:
        if isinstance(item, str):
            model_id = item.strip()
            label = model_id
        elif isinstance(item, dict):
            model_id = str(item.get("id") or item.get("slug") or item.get("model") or "").strip()
            label = str(
                item.get("display_name")
                or item.get("displayName")
                or item.get("label")
                or model_id
            ).strip()
        else:
            continue
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        models.append({"id": model_id, "label": label or model_id})
    models.sort(key=lambda item: (item["id"].casefold(), item["id"]))
    return models


def parse_response_text(data: dict[str, Any]) -> str:
    direct = data.get("output_text")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    chunks: list[str] = []
    for item in data.get("output", []):
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []):
            if isinstance(content, dict) and content.get("type") == "output_text":
                text = content.get("text")
                if isinstance(text, str) and text.strip():
                    chunks.append(text.strip())
    return "\n".join(chunks).strip()


def response_content_type(response: HttpResponse) -> str:
    """Return a normalized Content-Type when the response exposes one."""
    headers = getattr(response, "headers", None)
    if headers is None:
        return ""
    getter = getattr(headers, "get_content_type", None)
    if callable(getter):
        return str(getter()).split(";", 1)[0].strip().lower()
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return ""
    return str(getter("Content-Type", "")).split(";", 1)[0].strip().lower()


def stream_event_error(data: dict[str, Any]) -> str:
    """Extract a bounded error description without exposing a full event payload."""
    error = data.get("error")
    if isinstance(error, dict):
        message = str(error.get("message") or error.get("code") or "").strip()
        if message:
            return message[:MODEL_ERROR_DETAIL_CHARS]
    message = str(data.get("message") or "").strip()
    if message:
        return message[:MODEL_ERROR_DETAIL_CHARS]
    response = data.get("response")
    if isinstance(response, dict):
        error = response.get("error")
        if isinstance(error, dict):
            message = str(error.get("message") or error.get("code") or "").strip()
            if message:
                return message[:MODEL_ERROR_DETAIL_CHARS]
        details = response.get("incomplete_details")
        if isinstance(details, dict):
            reason = str(details.get("reason") or "").strip()
            if reason:
                return reason[:MODEL_ERROR_DETAIL_CHARS]
    return "no error detail"


def iter_sse_events(response: HttpResponse) -> Iterator[tuple[str, str]]:
    """Yield Server-Sent Event names and data payloads from a response body."""
    event_name = ""
    data_lines: list[str] = []
    for raw_line in response:
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
        if not line:
            if data_lines:
                yield event_name, "\n".join(data_lines)
            event_name = ""
            data_lines = []
            continue
        if line.startswith(":"):
            continue
        field, separator, value = line.partition(":")
        if not separator:
            continue
        if value.startswith(" "):
            value = value[1:]
        if field == "event":
            event_name = value
        elif field == "data":
            data_lines.append(value)
    if data_lines:
        yield event_name, "\n".join(data_lines)


def consume_sse_response(response: HttpResponse, started_at: float) -> str:
    """Collect one Responses API stream and require an explicit terminal event."""
    chunks: list[str] = []
    done_text = ""
    completed = False
    for event_name, payload in iter_sse_events(response):
        if time.monotonic() - started_at > MODEL_STREAM_TOTAL_TIMEOUT_SECONDS:
            raise RuntimeError(
                f"Model stream exceeded {MODEL_STREAM_TOTAL_TIMEOUT_SECONDS} seconds."
            )
        if payload == "[DONE]":
            completed = True
            break
        try:
            event = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Model stream returned invalid event JSON.") from exc
        if not isinstance(event, dict):
            continue
        event_type = str(event.get("type") or event_name).strip()
        if event_type == "response.output_text.delta":
            delta = event.get("delta")
            if isinstance(delta, str):
                chunks.append(delta)
        elif event_type == "response.output_text.done":
            text = event.get("text")
            if isinstance(text, str) and text:
                done_text = text
        elif event_type == "response.completed":
            final_response = event.get("response")
            if not chunks and isinstance(final_response, dict):
                final_text = parse_response_text(final_response)
                if final_text:
                    chunks.append(final_text)
            completed = True
            break
        elif event_type in {
            "response.failed", "response.incomplete", "response.cancelled",
            "response.canceled", "error",
        }:
            label = "incomplete" if event_type == "response.incomplete" else "failed"
            raise RuntimeError(f"Model stream {label}: {stream_event_error(event)}")
    if not completed:
        raise RuntimeError("Model stream ended before response.completed.")
    text = "".join(chunks) or done_text
    if not text.strip():
        raise RuntimeError("The model returned an empty response.")
    return text


class ModelService:
    """Resolve providers and call models without caching configuration or credentials."""

    def __init__(
        self,
        *,
        config_loader: Callable[[], dict[str, Any]],
        environ: Mapping[str, str],
        opener_factory: Callable[[HTTPRedirectHandler], HttpOpener],
    ) -> None:
        self._config_loader = config_loader
        self._environ = environ
        self._opener_factory = opener_factory

    def load_codex_config(self) -> dict[str, Any]:
        return self._config_loader()

    def load_runtime_config(
        self,
        provider_name: str = "",
        model_id: str = "",
    ) -> dict[str, str]:
        """Resolve one configured Codex provider/model pair for Sidecar model calls."""
        data = self.load_codex_config()
        selected_provider = provider_name.strip() or str(
            data.get("model_provider", DEFAULT_POLISH_PROVIDER)
        )
        providers = data.get("model_providers", {})
        provider = providers.get(selected_provider, {}) if isinstance(providers, dict) else {}
        if provider_name and (
            not isinstance(providers, dict) or selected_provider not in providers
        ):
            raise ValueError(f"未知的模型 Provider：{selected_provider}")
        provider = provider if isinstance(provider, dict) else {}
        base_url = str(provider.get("base_url", DEFAULT_OPENAI_BASE_URL))
        model = model_id.strip() or str(data.get("model", DEFAULT_POLISH_MODEL))
        token = self.provider_token(provider, base_url)
        return {
            "base_url": base_url.rstrip("/"),
            "model": model,
            "provider": selected_provider,
            "token": token,
        }

    def provider_token(self, provider: dict[str, Any], base_url: str) -> str:
        """Resolve explicit credentials, limiting implicit OpenAI keys to its HTTPS origin."""
        token = str(provider.get("experimental_bearer_token", "")).strip()
        env_key = str(provider.get("env_key", "")).strip()
        if not token and env_key:
            token = self._environ.get(env_key, "").strip()
        if token:
            return token
        try:
            parsed = urlsplit(base_url)
            is_openai = (
                not any(char.isspace() or ord(char) < 32 for char in base_url)
                and parsed.scheme == "https"
                and parsed.hostname == "api.openai.com"
                and parsed.port in {None, 443}
                and parsed.username is None
                and parsed.password is None
            )
        except ValueError:
            is_openai = False
        return self._environ.get("OPENAI_API_KEY", "").strip() if is_openai else ""

    def polish_provider_catalog(self) -> dict[str, Any]:
        data = self.load_codex_config()
        active_provider = str(data.get("model_provider", DEFAULT_POLISH_PROVIDER))
        active_model = str(data.get("model", DEFAULT_POLISH_MODEL))
        providers = data.get("model_providers", {})
        entries: list[dict[str, Any]] = []
        if isinstance(providers, dict):
            for name, value in providers.items():
                if not isinstance(value, dict):
                    continue
                base_url = str(value.get("base_url", DEFAULT_OPENAI_BASE_URL)).rstrip("/")
                has_auth = bool(self.provider_token(value, base_url))
                entries.append({
                    "id": str(name),
                    "label": str(name),
                    "base_url": base_url,
                    "active": str(name) == active_provider,
                    "has_auth": has_auth,
                })
        if active_provider not in {item["id"] for item in entries}:
            entries.insert(0, {
                "id": active_provider,
                "label": active_provider,
                "base_url": DEFAULT_OPENAI_BASE_URL,
                "active": True,
                "has_auth": bool(self._environ.get("OPENAI_API_KEY", "").strip()),
            })
        return {
            "active_provider": active_provider,
            "active_model_id": active_model,
            "providers": entries,
        }

    def list_polish_provider_models(
        self, provider_name: str, *,
        runtime: Mapping[str, str] | None = None,
    ) -> list[dict[str, str]]:
        if runtime is None:
            runtime = self.load_runtime_config(provider_name=provider_name)
        if not runtime["token"]:
            raise BridgeAuthError(f"Provider {provider_name} 缺少可用认证。")
        request = Request(
            f"{runtime['base_url']}/models",
            headers={
                "Accept": "application/json",
                "Authorization": f"Bearer {runtime['token']}",
            },
        )
        try:
            with self._opener_factory(NoRequestRedirect()).open(
                request, timeout=MODEL_LIST_TIMEOUT_SECONDS,
            ) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise RuntimeError(
                f"Provider {provider_name} 的模型列表返回 HTTP {exc.code}"
            ) from exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(
                f"Provider {provider_name} 的模型列表不可用：{exc}"
            ) from exc
        return normalize_provider_models(payload)

    def call_model(
        self, prompt: str, provider_name: str = "", model_id: str = "",
        *, runtime: Mapping[str, str] | None = None, stream: bool = True,
    ) -> str:
        if runtime is None:
            runtime = self.load_runtime_config(provider_name=provider_name, model_id=model_id)
        if not runtime["token"]:
            raise RuntimeError("No bearer token is available for the local model proxy.")
        payload_data = {
            "model": runtime["model"],
            "input": prompt,
            "max_output_tokens": (
                PLAN_ANALYSIS_OUTPUT_TOKENS if PLAN_ANALYSIS_CONTRACT_VERSION in prompt
                else DRAFT_ANALYSIS_OUTPUT_TOKENS if DRAFT_ANALYSIS_CONTRACT_VERSION in prompt
                else MAX_OUTPUT_TOKENS
            ),
            "store": False,
        }
        if stream:
            payload_data["stream"] = True
        payload = json.dumps(payload_data, ensure_ascii=False).encode("utf-8")
        timeout = MODEL_STREAM_IDLE_TIMEOUT_SECONDS if stream else MODEL_TIMEOUT_SECONDS
        request = Request(
            f"{runtime['base_url']}/responses",
            data=payload,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "text/event-stream" if stream else "application/json",
                "Authorization": f"Bearer {runtime['token']}",
            },
        )
        started_at = time.monotonic()
        try:
            with self._opener_factory(NoRequestRedirect()).open(
                request, timeout=timeout,
            ) as response:
                if response_content_type(response) == "text/event-stream":
                    try:
                        return consume_sse_response(response, started_at)
                    except (TimeoutError, OSError, HTTPException) as exc:
                        raise RuntimeError(f"Model stream interrupted: {exc}") from exc
                data = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:MODEL_ERROR_DETAIL_CHARS]
            raise RuntimeError(f"Model proxy returned HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise RuntimeError(f"Model proxy is unavailable: {exc.reason}") from exc
        text = parse_response_text(data)
        if not text:
            raise RuntimeError("The model returned an empty response.")
        return text
