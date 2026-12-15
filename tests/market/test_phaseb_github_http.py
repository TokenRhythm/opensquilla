"""Phase B: the default GitHub HTTPS getter and commit resolution.

The stdlib getter is driven through a fake ``urlopen``: success, HTTP
failure, network failure, oversized bodies and token handling.  Each case
asserts the error string is a fixed label -- the token must never appear in a
value a caller can log.
"""

from __future__ import annotations

import base64
import json
import urllib.error
from typing import Any

import pytest

from opensquilla.market.sources import github_transport
from opensquilla.market.sources.github_transport import (
    DEFAULT_TIMEOUT_SECONDS,
    MAX_RESPONSE_BYTES,
    USER_AGENT,
    GitHubTransport,
    default_https_get,
)

COMMIT = "0123456789abcdef0123456789abcdef01234567"
# Keep the fake suffix below the release-hygiene secret-shape threshold so the
# public tree never carries a credential-shaped literal.
TOKEN = "ghp_phaseb_fake_token"


class _Response:
    """Minimal ``http.client.HTTPResponse`` stand-in."""

    def __init__(self, body: bytes) -> None:
        self._body = body

    def read(self, size: int = -1) -> bytes:
        if size is None or size < 0:
            return self._body
        return self._body[:size]

    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *exc_info: Any) -> bool:
        return False


def _install_urlopen(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[tuple[Any, Any]]:
    calls: list[tuple[Any, Any]] = []

    def fake_urlopen(request: Any, timeout: Any = None) -> Any:
        calls.append((request, timeout))
        return handler(request)

    monkeypatch.setattr(github_transport.urllib.request, "urlopen", fake_urlopen)
    return calls


@pytest.fixture(autouse=True)
def _no_real_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("GH_TOKEN", raising=False)


def test_getter_sends_the_documented_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    requested: dict[str, Any] = {}

    def handler(request: Any) -> _Response:
        requested["url"] = request.full_url
        requested["method"] = request.get_method()
        requested["user_agent"] = request.get_header("User-agent")
        requested["accept"] = request.get_header("Accept")
        requested["authorization"] = request.get_header("Authorization")
        return _Response(b'{"ok": true}')

    calls = _install_urlopen(monkeypatch, handler)
    body, error = default_https_get(token=TOKEN)(
        "https://api.github.com/repos/acme/personas"
    )
    assert error == ""
    assert body == b'{"ok": true}'
    assert requested == {
        "url": "https://api.github.com/repos/acme/personas",
        "method": "GET",
        "user_agent": USER_AGENT,
        "accept": "application/vnd.github+json",
        "authorization": "Bearer " + TOKEN,
    }
    assert calls[0][1] == DEFAULT_TIMEOUT_SECONDS


def test_token_falls_back_to_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str | None] = []
    _install_urlopen(
        monkeypatch,
        lambda request: (seen.append(request.get_header("Authorization")), _Response(b""))[1],
    )

    default_https_get()("https://api.github.com/repos/acme/personas")
    monkeypatch.setenv("GITHUB_TOKEN", "from-github-token")
    default_https_get()("https://api.github.com/repos/acme/personas")
    monkeypatch.delenv("GITHUB_TOKEN")
    monkeypatch.setenv("GH_TOKEN", "from-gh-token")
    default_https_get()("https://api.github.com/repos/acme/personas")
    # An explicit token always wins over the environment.
    default_https_get(token="explicit")("https://api.github.com/repos/acme/personas")

    assert seen == [
        None,
        "Bearer from-github-token",
        "Bearer from-gh-token",
        "Bearer explicit",
    ]


def test_http_and_network_failures_are_fixed_labels(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def http_error(request: Any) -> _Response:
        raise urllib.error.HTTPError(
            request.full_url, 404, "Not Found", {}, None  # type: ignore[arg-type]
        )

    getter = default_https_get(token=TOKEN)
    _install_urlopen(monkeypatch, http_error)
    body, error = getter("https://api.github.com/repos/acme/missing")
    assert (body, error) == (b"", "http-404")
    assert TOKEN not in error

    def network_error(request: Any) -> _Response:
        raise urllib.error.URLError(ValueError("connection refused"))

    _install_urlopen(monkeypatch, network_error)
    body, error = getter("https://api.github.com/repos/acme/personas")
    assert (body, error) == (b"", "network-error (ValueError)")
    assert TOKEN not in error


def test_non_https_urls_are_refused_without_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("the getter must not reach the network")

    monkeypatch.setattr(github_transport.urllib.request, "urlopen", _boom)
    body, error = default_https_get()("http://api.github.com/repos/acme/personas")
    assert (body, error) == (b"", "invalid-request (transport fetches https only)")


def test_oversized_bodies_are_reported_as_truncated(monkeypatch: pytest.MonkeyPatch) -> None:
    oversized = b"x" * (MAX_RESPONSE_BYTES + 64)
    _install_urlopen(monkeypatch, lambda request: _Response(oversized))
    body, error = default_https_get()("https://api.github.com/repos/acme/personas")
    assert (body, error) == (b"", "invalid-response (truncated)")


def test_invalid_timeout_and_token_types_are_rejected() -> None:
    with pytest.raises(ValueError):
        default_https_get(timeout=0)
    with pytest.raises(ValueError):
        default_https_get(timeout=-1.0)
    with pytest.raises(TypeError):
        default_https_get(token=123)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# api_root validation: https only, no credentials, no traversal
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("api_root", "expected"),
    [
        ("https://api.github.com", "https://api.github.com"),
        ("https://ghe.example/api/v3/", "https://ghe.example/api/v3"),
        ("https://api.github.com:8443", "https://api.github.com:8443"),
    ],
)
def test_https_api_roots_are_accepted(api_root: str, expected: str) -> None:
    transport = GitHubTransport(api_root=api_root)
    assert transport.api_root == expected


@pytest.mark.parametrize(
    "api_root",
    [
        "",
        "   ",
        "api.github.com",
        "http://api.github.com",
        "https://",
        "https://user:secret@api.github.com",
        "https://api.github.com/x?y=1",
        "https://api.github.com/#frag",
        "https://api.github.com/a/../b",
        "https://api.github.com:0",
        "https://api.github.com:99999",
        "https://api.github.com/\x00",
    ],
)
def test_non_https_or_ambiguous_api_roots_are_rejected(api_root: str) -> None:
    with pytest.raises(ValueError):
        GitHubTransport(api_root=api_root)


# ---------------------------------------------------------------------------
# commit resolution
# ---------------------------------------------------------------------------


def test_default_construction_stays_offline() -> None:
    transport = GitHubTransport()
    assert transport.api_root == "https://api.github.com"
    for result in (
        transport.fetch_tree("acme/personas", COMMIT),
        transport.fetch_blob("acme/personas", COMMIT, "a" * 40),
        transport.resolve_commit("acme/personas"),
        transport.resolve_commit("acme/personas", "main"),
    ):
        assert result[1].startswith("unreachable")


def test_with_default_https_injects_the_stdlib_getter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a pinned ref must not open a socket")

    monkeypatch.setattr(github_transport.urllib.request, "urlopen", _boom)
    transport = GitHubTransport.with_default_https(api_root="https://ghe.example/api/v3/")
    assert callable(transport._http_get)
    assert transport.api_root == "https://ghe.example/api/v3"
    assert transport.resolve_commit("acme/personas", COMMIT) == (COMMIT, "")


def test_resolve_commit_uses_the_commits_endpoints() -> None:
    urls: list[str] = []

    def http_get(url: str) -> tuple[bytes, str]:
        urls.append(url)
        if url.endswith("/commits?per_page=1"):
            return json.dumps([{"sha": COMMIT}]).encode("utf-8"), ""
        return json.dumps({"sha": COMMIT}).encode("utf-8"), ""

    transport = GitHubTransport(http_get=http_get)
    assert transport.resolve_commit("acme/personas") == (COMMIT, "")
    assert urls == ["https://api.github.com/repos/acme/personas/commits?per_page=1"]

    urls.clear()
    assert transport.resolve_commit("acme/personas", "release/1.0") == (COMMIT, "")
    assert urls == [
        "https://api.github.com/repos/acme/personas/commits/release/1.0"
    ]


def test_resolve_commit_rejects_bad_requests_and_shas() -> None:
    transport = GitHubTransport(http_get=lambda url: (b'{"sha": "nope"}', ""))
    assert transport.resolve_commit("acme/personas") == ("", "invalid-response (commit sha)")
    assert transport.resolve_commit("nonsense") == ("", "invalid-request")
    assert transport.resolve_commit("acme/personas", "../etc") == ("", "invalid-request")
    assert transport.resolve_commit("acme/personas")[1].startswith("invalid-response")

    with pytest.raises(TypeError):
        GitHubTransport(
            api_root="https://api.github.com", http_get="not-callable"  # type: ignore[arg-type]
        )


# ---------------------------------------------------------------------------
# blob decoding (t12 regression: the blob API wraps base64 with newlines)
# ---------------------------------------------------------------------------

T12_TEXT = "# t12 manifest\n" + "x" * 433 + "\n"
T12_WRAP = 60


def _blob_response(content: str, encoding: str = "base64") -> GitHubTransport:
    """Transport whose blob endpoint returns one fixed payload."""

    body = json.dumps({"encoding": encoding, "content": content}).encode("utf-8")
    return GitHubTransport(http_get=lambda url: (body, ""))


def _wrapped(text: str, newline: str) -> str:
    encoded = base64.b64encode(text.encode("utf-8")).decode("ascii")
    lines = [encoded[i:i + T12_WRAP] for i in range(0, len(encoded), T12_WRAP)]
    return newline.join(lines) + newline


@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_github_newline_wrapped_blob_content_is_accepted(newline: str) -> None:
    wrapped = _wrapped(T12_TEXT, newline)
    # The t12 real-blob probe: 610 chars, 10 newlines around 449 decoded bytes.
    assert wrapped.count(newline) == 10
    if newline == "\n":
        assert len(wrapped) == 610
    transport = _blob_response(wrapped)
    assert transport.fetch_blob("acme/personas", COMMIT, "a" * 40) == (T12_TEXT, "")


def test_single_line_blob_content_is_still_accepted() -> None:
    encoded = base64.b64encode(T12_TEXT.encode("utf-8")).decode("ascii")
    transport = _blob_response(encoded)
    assert transport.fetch_blob("acme/personas", COMMIT, "a" * 40) == (T12_TEXT, "")


def test_wrapped_blob_with_a_stray_character_is_still_rejected() -> None:
    wrapped = _wrapped(T12_TEXT, "\n")
    broken = wrapped[:T12_WRAP] + "!" + wrapped[T12_WRAP:]
    transport = _blob_response(broken)
    assert transport.fetch_blob("acme/personas", COMMIT, "a" * 40) == (
        "",
        "invalid-response (blob payload)",
    )


def test_wrapped_blob_with_broken_padding_is_still_rejected() -> None:
    padded = base64.b64encode(T12_TEXT.encode("utf-8")).decode("ascii")
    assert padded.endswith("=")
    truncated = padded.rstrip("=")
    broken = "\n".join(
        truncated[i:i + T12_WRAP] for i in range(0, len(truncated), T12_WRAP)
    ) + "\n"
    transport = _blob_response(broken)
    assert transport.fetch_blob("acme/personas", COMMIT, "a" * 40) == (
        "",
        "invalid-response (blob payload)",
    )


def test_wrapped_blob_that_is_not_utf8_is_still_rejected() -> None:
    encoded = base64.b64encode(b"\xff\xfe\xfd").decode("ascii")
    wrapped = "\n".join(
        encoded[i:i + T12_WRAP] for i in range(0, len(encoded), T12_WRAP)
    )
    transport = _blob_response(wrapped)
    assert transport.fetch_blob("acme/personas", COMMIT, "a" * 40) == (
        "",
        "invalid-response (blob is not utf-8)",
    )


def test_non_base64_blob_encoding_is_still_rejected() -> None:
    transport = _blob_response("plain text", encoding="utf-8")
    assert transport.fetch_blob("acme/personas", COMMIT, "a" * 40) == (
        "",
        "invalid-response (blob encoding)",
    )
