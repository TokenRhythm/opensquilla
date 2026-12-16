"""Context adapter contracts over real loopback HTTP requests."""

from __future__ import annotations

import json
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from opensquilla.search.providers.context import ContextSearchProvider
from opensquilla.search.types import SearchProviderError


@pytest.fixture
def endpoint():
    state = {"status": 200, "body": {"results": []}, "requests": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state["requests"].append(
                {
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                    "body": json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                }
            )
            body = state["body"]
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(state["status"])
            self.send_header("Content-Length", str(len(data)))
            if state["status"] == 302:
                self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/trap")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    class Transport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            async with httpx.AsyncClient(trust_env=False) as client:
                response = await client.request(
                    request.method,
                    f"http://127.0.0.1:{server.server_port}{request.url.path}",
                    headers=request.headers,
                    content=request.content,
                    follow_redirects=False,
                )
                return httpx.Response(
                    response.status_code,
                    headers=response.headers,
                    content=response.content,
                    request=request,
                )

    try:
        yield state, Transport()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def row(**kwargs):
    return {
        "url": "https://example.com/source",
        "title": "Source",
        "description": "Search description",
        "highlights": {"code": "SUCCESS", "highlights": ["Relevant passage"]},
        **kwargs,
    }


@pytest.mark.asyncio
async def test_context_posts_highlights_and_maps_cited_excerpts(endpoint):
    state, transport = endpoint
    state["body"] = {"results": [row(), row()]}
    results = await ContextSearchProvider(api_key="synthetic-key", transport=transport).search(
        "c++ 中文", 1
    )
    assert len(results) == 1
    assert results[0].provider == results[0].source == "context"
    assert results[0].url == "https://example.com/source"
    assert results[0].highlights == ["Relevant passage"]
    assert "Relevant passage" in results[0].snippet
    assert state["requests"] == [
        {
            "path": "/v1/web/search",
            "auth": "Bearer synthetic-key",
            "body": {"query": "c++ 中文", "numResults": 1, "highlightsOptions": {"enabled": True}},
        }
    ]


@pytest.mark.asyncio
async def test_context_empty_and_unavailable_highlights_are_truthful(endpoint):
    state, transport = endpoint
    provider = ContextSearchProvider(api_key="synthetic-key", transport=transport)
    assert await provider.search("query") == []
    for highlights in [None, {"code": "FAILED"}, {"code": "SUCCESS", "highlights": []}]:
        state["body"] = {"results": [row(highlights=highlights)]}
        result = (await provider.search("query"))[0]
        assert result.highlights == []
        assert "Description" in result.snippet and "Search description" in result.snippet


@pytest.mark.asyncio
async def test_context_rejects_malformed_partial_and_unsafe_results(endpoint):
    state, transport = endpoint
    provider = ContextSearchProvider(api_key="synthetic-key", transport=transport)
    for data in [
        None,
        [],
        {},
        {"results": None},
        {"results": [], "partial": True},
        {"results": [None]},
        {"results": [row(url="https://user:secret@example.com")]},
        {"results": [row(url="https://:443/path")]},
        {"results": [row(url="https://example.com:99999")]},
        {"results": [row(title=1)]},
        {"results": [row(highlights={"code": "SUCCESS", "highlights": [1]})]},
        b"not json",
        b'{"results":[]}' + b" " * (2 * 1024 * 1024),
    ]:
        state["body"] = data
        with pytest.raises(SearchProviderError) as caught:
            await provider.search("query")
        assert caught.value.kind == "parse" and not caught.value.retryable


@pytest.mark.asyncio
async def test_context_status_and_trace_do_not_reflect_credentials(endpoint):
    state, transport = endpoint
    secret = 'synthetic-"\\-credential'
    provider = ContextSearchProvider(api_key=secret, transport=transport)
    for status, kind, retryable in [
        (302, "http", False),
        (401, "auth", False),
        (402, "http", False),
        (403, "auth", False),
        (429, "rate_limit", True),
        (500, "http", True),
    ]:
        state.update(status=status, body={"message": secret})
        count = len(state["requests"])
        with pytest.raises(SearchProviderError) as caught:
            await provider.search("query")
        assert caught.value.kind == kind and caught.value.retryable is retryable
        assert caught.value.status_code == status
        assert len(state["requests"]) == count + 1
        trace = "".join(traceback.format_exception(caught.value))
        assert (
            secret not in trace
            and repr(secret)[1:-1] not in trace
            and json.dumps(secret)[1:-1] not in trace
        )
        assert caught.value.__context__ is None


@pytest.mark.asyncio
async def test_context_invalid_input_and_key_never_make_requests(endpoint, monkeypatch):
    state, transport = endpoint
    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    provider = ContextSearchProvider(transport=transport)
    with pytest.raises(SearchProviderError):
        await provider.search("query")
    for key in ["bad\nkey", "é"]:
        with pytest.raises(SearchProviderError):
            ContextSearchProvider(api_key=key, transport=transport)
    provider = ContextSearchProvider(api_key="synthetic-key", transport=transport)
    for query in [None, "", " ", "界" * 501]:
        with pytest.raises(SearchProviderError):
            await provider.search(query)
    for count in [0, 21, True, "3"]:
        with pytest.raises(SearchProviderError):
            await provider.search("query", count)
    assert state["requests"] == []


def test_context_measured_credits_never_invent_dollars():
    from opensquilla.provider.metered_http import response_measurement

    for value in [0, 3]:
        meters, settlement = response_measurement(
            provider="context",
            operation="web_search",
            base_url="https://api.context.dev/v1",
            payload={"key_metadata": {"credits_consumed": value}},
        )
        credits = [m for m in meters if m.metric == "search_credits"]
        assert (
            len(credits) == 1 and credits[0].quantity == str(value) and credits[0].unit == "credit"
        )
        assert settlement is None
    for value in [True, -1, "NaN"]:
        meters, settlement = response_measurement(
            provider="context",
            operation="web_search",
            payload={"key_metadata": {"credits_consumed": value}},
        )
        credits = [m for m in meters if m.metric == "search_credits"]
        assert len(credits) == 1 and credits[0].known is False and credits[0].quantity is None
        assert settlement is None


def test_context_selection_is_explicit_and_old_defaults_stay_unchanged(monkeypatch):
    from opensquilla.search.registry import get_provider_spec
    from opensquilla.search.runtime_config import SearchRuntimeConfig, resolve_search_runtime
    from opensquilla.search.types import SearchOptions

    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    assert resolve_search_runtime(SearchRuntimeConfig()).execution_plan(
        SearchOptions(query="q")
    ).provider_names == ("duckduckgo",)
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "synthetic-key")
    runtime = resolve_search_runtime(SearchRuntimeConfig())
    assert runtime.provider_order(SearchOptions(query="q")) == ("context", "duckduckgo")
    assert runtime.provider_order(SearchOptions(query="q", recency="day")) == ("duckduckgo",)
    assert runtime.provider_order(SearchOptions(query="q", include_domains=("example.com",))) == (
        "duckduckgo",
    )
    assert runtime.execution_plan(SearchOptions(query="q", provider="context")).provider_names == (
        "context",
    )
    assert get_provider_spec("context").env_key == "CONTEXT_DEV_API_KEY"
    assert runtime.build_provider("context").name == "context"

    for key in [
        "BOCHA_SEARCH_API_KEY",
        "TAVILY_API_KEY",
        "IQS_SEARCH_API_KEY",
        "BRAVE_SEARCH_API_KEY",
        "EXA_API_KEY",
    ]:
        monkeypatch.setenv(key, "synthetic-key")
    runtime = resolve_search_runtime(SearchRuntimeConfig())
    assert runtime.provider_order(SearchOptions(query="q")) == (
        "bocha",
        "tavily",
        "iqs",
        "brave",
        "exa",
        "context",
        "duckduckgo",
    )


@pytest.mark.asyncio
async def test_configured_context_native_canonical_path_and_explicit_recency(endpoint, monkeypatch):
    from opensquilla.search.canonical import run_canonical_web_search
    from opensquilla.search.runtime_config import SearchRuntimeConfig, resolve_search_runtime
    from opensquilla.search.types import SearchOptions

    state, transport = endpoint
    state["body"] = {"results": [row()]}
    monkeypatch.delenv("CONTEXT_DEV_API_KEY", raising=False)
    runtime = resolve_search_runtime(
        SearchRuntimeConfig(provider="context", api_key="synthetic-key")
    )
    assert runtime.provider_order(SearchOptions(query="q")) == ("context", "duckduckgo")

    def factory(name):
        assert name == "context"
        return ContextSearchProvider(transport=transport, **runtime.provider_kwargs(name))

    result = await run_canonical_web_search(
        SearchOptions(query="query"), runtime=runtime, provider_factory=factory, use_cache=False
    )
    assert result["ok"] is True and result["provider_attempts"] == [
        {"provider": "context", "status": "success"}
    ]
    assert result["results"][0]["provider"] == "context"
    result = await run_canonical_web_search(
        SearchOptions(
            query="query", provider="context", recency="day", include_domains=("example.com",)
        ),
        runtime=runtime,
        provider_factory=factory,
        use_cache=False,
    )
    assert result["ok"] is True and result["diagnostics"]["recency_degraded"] is True
