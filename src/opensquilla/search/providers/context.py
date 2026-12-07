"""Context.dev search with query-relevant Highlights."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx

from opensquilla.search.registry import register_provider
from opensquilla.search.retry_policy import is_retryable_http_status
from opensquilla.search.types import (
    SearchErrorKind,
    SearchProviderError,
    SearchProviderSpec,
    SearchResult,
)
from opensquilla.secrets import clean_header_secret
from opensquilla.usage_request import accounted_request

_API_URL = "https://api.context.dev/v1/web/search"
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class ContextSearchProvider:
    """Optional Context search; returned excerpts are not full page contents."""

    name = "context"

    def __init__(
        self,
        api_key: str = "",
        proxy: str = "",
        use_env_proxy: bool = False,
        diagnostics: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        key = ""
        valid = False
        try:
            key = clean_header_secret(
                api_key or os.environ.get("CONTEXT_DEV_API_KEY", ""), label="Context API key"
            )
            valid = (
                all(33 <= ord(c) <= 126 for c in key)
                and key.upper() not in {"YOUR_API_KEY", "YOUR_CONTEXT_API_KEY"}
                and not key.startswith("<")
            )
        except ValueError:
            pass
        if not valid:
            del key, api_key, proxy
            raise SearchProviderError(
                self.name,
                "auth",
                "Context API key is invalid; replace placeholders and remove "
                "non-ASCII or control characters.",
            )
        self._api_key = key
        self._proxy = proxy or None
        self._trust_env = bool(use_env_proxy) and not self._proxy
        self._diagnostics = bool(diagnostics)
        self._transport = transport

    async def search(self, query: str, max_results: int = 5) -> list[SearchResult]:
        if not self._api_key:
            raise SearchProviderError(self.name, "auth", "Context API key not set")
        if not isinstance(query, str) or not query.strip() or len(query) > 500:
            raise SearchProviderError(
                self.name, "parse", "Context query must contain 1 to 500 characters."
            )
        if type(max_results) is not int or not 1 <= max_results <= 20:
            raise SearchProviderError(
                self.name, "parse", "Context result count must be an integer from 1 to 20."
            )
        data = await self._request(query, max_results)
        results = _results(data, max_results)
        data = None
        if results is None:
            raise SearchProviderError(
                self.name, "parse", "Context returned invalid or partial search results."
            )
        return results

    async def _request(self, query: str, max_results: int) -> dict[str, Any]:
        kind: SearchErrorKind = "parse"
        message = "Context search returned invalid response data."
        status: int | None = None
        retryable = False
        data: Any = None
        try:
            async with httpx.AsyncClient(
                timeout=15.0,
                proxy=self._proxy,
                trust_env=self._trust_env,
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = await accounted_request(
                    client,
                    "POST",
                    _API_URL,
                    provider=self.name,
                    operation="web_search",
                    base_url="https://api.context.dev/v1",
                    json={
                        "query": query,
                        "numResults": max_results,
                        "highlightsOptions": {"enabled": True},
                    },
                    headers={
                        "Authorization": f"Bearer {self._api_key}",
                        "Content-Type": "application/json",
                    },
                )
                status = response.status_code
                if status == 200:
                    if len(response.content) > _MAX_RESPONSE_BYTES:
                        raise ValueError
                    data = response.json()
                    if isinstance(data, dict) and data.get("partial", False) is False:
                        return data
                else:
                    kind = (
                        "auth"
                        if status in {401, 403}
                        else "rate_limit"
                        if status == 429
                        else "http"
                    )
                    retryable = is_retryable_http_status(status)
                    guidance = "credits exhausted" if status == 402 else "request failed"
                    message = f"Context search {guidance} (HTTP {status})."
        except httpx.TimeoutException:
            kind, message, retryable = "timeout", "Context search request timed out.", True
        except httpx.InvalidURL:
            kind, message = "network", "Context search proxy configuration is invalid."
        except httpx.HTTPError:
            kind, message, retryable = "network", "Context search network request failed.", True
        except (ValueError, RecursionError):
            pass
        data = None
        raise SearchProviderError(self.name, kind, message, retryable=retryable, status_code=status)


def _valid_url(value: object) -> bool:
    if not isinstance(value, str) or any(
        c.isspace() or ord(c) < 32 or ord(c) == 127 or c == "\\" for c in value
    ):
        return False
    try:
        parsed = urlsplit(value)
        host = unquote(parsed.hostname or "")
        return (
            parsed.scheme in {"http", "https"}
            and bool(host)
            and parsed.username is None
            and parsed.password is None
            and parsed.port != 0
            and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in "/\\?#@" for c in host)
        )
    except ValueError:
        return False


def _results(data: dict[str, Any], max_results: int) -> list[SearchResult] | None:
    rows = data.get("results")
    if not isinstance(rows, list):
        return None
    results = []
    for row in rows:
        if (
            not isinstance(row, dict)
            or not _valid_url(row.get("url"))
            or not isinstance(row.get("title"), str)
            or (row.get("description") is not None and not isinstance(row["description"], str))
        ):
            return None
        passages = []
        highlights = row.get("highlights")
        if highlights is not None:
            if (
                not isinstance(highlights, dict)
                or not isinstance(highlights.get("code"), str)
                or not highlights["code"].strip()
            ):
                return None
            if highlights["code"] == "SUCCESS":
                values = highlights.get("highlights")
                if values is not None and (
                    not isinstance(values, list) or any(not isinstance(p, str) for p in values)
                ):
                    return None
                passages = [p[:1000] for p in (values or []) if p.strip()][:3]
        content = (
            "Search Highlights:\n\n" + "\n".join(passages)
            if passages
            else "Description (Highlights unavailable): " + (row.get("description") or "")[:1000]
        )
        results.append(
            SearchResult(
                title=row["title"],
                url=row["url"],
                snippet=content,
                content=content,
                highlights=passages,
                source="context",
                provider="context",
            )
        )
    return results[:max_results]


register_provider(
    "context",
    ContextSearchProvider,
    SearchProviderSpec(
        provider_id="context",
        requires_api_key=True,
        env_key="CONTEXT_DEV_API_KEY",
        capabilities=frozenset({"web", "content"}),
    ),
)
