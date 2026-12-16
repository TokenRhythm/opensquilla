"""Injectable GitHub transport for the staged market sources (SPEC-002 §4).

The phase-A surfaces ship **no default network transport**: the market layer
stays an offline indexer until a surface explicitly injects one (the same
stance ``read_surface.unresolvable_tap_fetcher`` takes for taps).  This
module is the reusable skeleton phase B will wire to real HTTP:

* :meth:`GitHubTransport.fetch_tree` lists a pinned repository tree
  (``GET /repos/{owner}/{repo}/git/trees/{commit}?recursive=1``) and returns
  the exact ``(entries, error)`` shape :class:`~.base.TapSource` expects.
* :meth:`GitHubTransport.fetch_blob` fetches one pinned blob
  (``GET /repos/{owner}/{repo}/git/blobs/{sha}``) and decodes GitHub's
  base64 envelope to text; it is the injected body reader
  :class:`~.agency_agents.AgencyAgentsSource` opts into for frontmatter.

The HTTP call itself is a ``http_get(url) -> (body_bytes, error)`` callable
passed to the constructor.  Without one every fetch returns an
``unreachable`` error string, so importing or constructing the transport
can never perform I/O.

Phase B adds an *injectable* stdlib HTTPS implementation rather than a
default network posture: :func:`default_https_get` builds the getter and
:meth:`GitHubTransport.with_default_https` hands back a transport already
wired to it, while ``GitHubTransport()`` stays offline.  ``api_root`` is
validated as an ``https`` origin with no credentials, query, fragment or
``..`` traversal, so configuration can never redirect the fixed REST paths
to another scheme, host or local path.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

__all__ = [
    "DEFAULT_TIMEOUT_SECONDS",
    "GitHubTransport",
    "HttpGetter",
    "MAX_RESPONSE_BYTES",
    "USER_AGENT",
    "default_https_get",
]

HttpGetter = Callable[[str], tuple[bytes, str]]
"""``http_get(url) -> (body_bytes, error)``; an empty error means success."""

UNREACHABLE = (
    "unreachable (no github transport injected; SPEC-002 §4: surfaces inject)"
)

_OWNER_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_REF_RE = re.compile(r"^[A-Za-z0-9_.\-/]{1,255}$")
_TREE_PATH = "/repos/{owner_repo}/git/trees/{commit}?recursive=1"
_BLOB_PATH = "/repos/{owner_repo}/git/blobs/{blob}"
_COMMIT_PATH = "/repos/{owner_repo}/commits/{ref}"
_COMMITS_PATH = "/repos/{owner_repo}/commits?per_page=1"

DEFAULT_TIMEOUT_SECONDS = 15.0
"""Socket timeout for the injected HTTPS getter; no call may hang a build."""

MAX_RESPONSE_BYTES = 4 * 1024 * 1024
"""Hard cap on one HTTP body; larger payloads report a truncated response."""

USER_AGENT = "opensquilla-market/0.5"
"""Stable User-Agent so GitHub can attribute (and rate-limit) market builds."""

_TOKEN_ENV = ("GITHUB_TOKEN", "GH_TOKEN")
"""Environment variables read for an optional read-only API token."""


class GitHubTransport:
    """GitHub REST fetcher with no built-in transport.

    ``api_root`` is the only endpoint knob; the paths are fixed so a caller
    cannot smuggle an arbitrary URL through the source configuration.
    """

    def __init__(
        self,
        *,
        http_get: HttpGetter | None = None,
        api_root: str = "https://api.github.com",
    ) -> None:
        if http_get is not None and not callable(http_get):
            raise TypeError("http_get must be callable")
        self._http_get = http_get
        self.api_root = _validate_api_root(api_root)

    @classmethod
    def with_default_https(
        cls,
        *,
        api_root: str = "https://api.github.com",
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        token: str | None = None,
    ) -> GitHubTransport:
        """Return a transport wired to :func:`default_https_get`.

        Callers opt in explicitly (CLI build surfaces do); constructing the
        class bare stays offline so importing this module can never perform
        I/O.
        """

        return cls(
            http_get=default_https_get(timeout=timeout, token=token),
            api_root=api_root,
        )

    # -- tree --------------------------------------------------------------

    def fetch_tree(
        self, owner_repo: str, commit: str
    ) -> tuple[list[tuple[str, str]], str]:
        """Return ``([(path, blob_oid)], error)`` for one pinned commit."""

        if not _valid_request(owner_repo, commit):
            return [], "invalid-request"
        if self._http_get is None:
            return [], UNREACHABLE
        url = self.api_root + _TREE_PATH.format(owner_repo=owner_repo, commit=commit)
        body, error = self._http_get(url)
        if error:
            return [], error
        payload, error = _decode_json(body)
        if error:
            return [], error
        tree = payload.get("tree")
        if not isinstance(tree, list):
            return [], "invalid-response (tree)"
        if payload.get("truncated") is True:
            # A truncated tree silently drops personas: fail loudly instead.
            return [], "truncated tree response"
        entries: list[tuple[str, str]] = []
        for item in tree:
            if not isinstance(item, dict) or item.get("type") != "blob":
                continue
            path = item.get("path")
            sha = item.get("sha")
            if isinstance(path, str) and isinstance(sha, str) and _HEX40_RE.match(sha):
                entries.append((path, sha))
        entries.sort(key=lambda item: item[0])
        return entries, ""

    # -- blob --------------------------------------------------------------

    def fetch_blob(self, owner_repo: str, commit: str, blob_sha: str) -> tuple[str, str]:
        """Return ``(markdown_text, error)`` for one pinned blob object."""

        if not _valid_request(owner_repo, commit) or not _HEX40_RE.match(blob_sha):
            return "", "invalid-request"
        if self._http_get is None:
            return "", UNREACHABLE
        url = self.api_root + _BLOB_PATH.format(
            owner_repo=owner_repo, blob=blob_sha
        )
        body, error = self._http_get(url)
        if error:
            return "", error
        payload, error = _decode_json(body)
        if error:
            return "", error
        encoded = payload.get("content")
        encoding = payload.get("encoding")
        if encoding != "base64" or not isinstance(encoded, str):
            return "", "invalid-response (blob encoding)"
        try:
            # The blob API wraps base64 at ~60 characters with newlines (t12
            # real blob: 610 chars, 10 newlines). Strip only that wrapping and
            # keep strict validation, so any other stray byte or bad padding
            # still fails the fetch.
            wrapped = encoded.replace("\r", "").replace("\n", "")
            raw = base64.b64decode(wrapped, validate=True)
        except (binascii.Error, ValueError):
            return "", "invalid-response (blob payload)"
        try:
            return raw.decode("utf-8-sig"), ""
        except UnicodeDecodeError:
            return "", "invalid-response (blob is not utf-8)"

    # -- commit ------------------------------------------------------------

    def resolve_commit(self, owner_repo: str, ref: str = "") -> tuple[str, str]:
        """Return ``(commit_sha, error)`` for one branch, tag or commit ref.

        An empty ``ref`` resolves the repository default branch through
        ``GET /repos/{owner}/{repo}/commits?per_page=1``; a 40-hex ref is
        returned unchanged so an already-pinned registration never needs the
        network.
        """

        if not _OWNER_REPO_RE.match(owner_repo):
            return "", "invalid-request"
        if not ref:
            url = self.api_root + _COMMITS_PATH.format(owner_repo=owner_repo)
        elif _HEX40_RE.match(ref):
            return ref, ""
        elif _valid_ref(ref):
            url = self.api_root + _COMMIT_PATH.format(
                owner_repo=owner_repo, ref=urllib.parse.quote(ref, safe="/._-")
            )
        else:
            return "", "invalid-request"
        if self._http_get is None:
            return "", UNREACHABLE
        body, error = self._http_get(url)
        if error:
            return "", error
        payload, error = _load_json(body)
        if error:
            return "", error
        if isinstance(payload, dict):
            sha = payload.get("sha")
        elif isinstance(payload, list) and payload and isinstance(payload[0], dict):
            sha = payload[0].get("sha")
        else:
            sha = None
        if not isinstance(sha, str) or not _HEX40_RE.match(sha):
            return "", "invalid-response (commit sha)"
        return sha, ""


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def default_https_get(
    *,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    token: str | None = None,
) -> HttpGetter:
    """Build the stdlib HTTPS getter phase-B surfaces inject.

    The token (explicit argument, else ``GITHUB_TOKEN``, else ``GH_TOKEN``)
    only ever travels in the ``Authorization`` header.  Returned errors are
    fixed status/exception labels, so neither the token nor other request
    headers can reach a log line, diagnostic, or traceback raised to users.
    """

    if not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError("timeout must be a positive number")
    resolved = _resolve_token(token)
    headers = {"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"}
    if resolved:
        headers["Authorization"] = "Bearer " + resolved

    def http_get(url: str) -> tuple[bytes, str]:
        if not isinstance(url, str) or not url.startswith("https://"):
            return b"", "invalid-request (transport fetches https only)"
        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as exc:
            return b"", f"http-{exc.code}"
        except urllib.error.URLError as exc:
            return b"", f"network-error ({type(exc.reason).__name__})"
        except Exception as exc:  # noqa: BLE001 - the getter contract never raises
            return b"", f"network-error ({type(exc).__name__})"
        if len(body) > MAX_RESPONSE_BYTES:
            return b"", "invalid-response (truncated)"
        return body, ""

    return http_get


def _resolve_token(token: str | None) -> str:
    if token is not None:
        if not isinstance(token, str):
            raise TypeError("token must be a string")
        return token.strip()
    for name in _TOKEN_ENV:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def _validate_api_root(api_root: str) -> str:
    """Reject anything but a plain ``https`` origin (plus an optional path)."""

    if not isinstance(api_root, str) or not api_root.strip():
        raise ValueError("api_root must be a non-empty https URL")
    raw = api_root.strip().rstrip("/")
    if any(ord(char) < 32 or ord(char) == 127 for char in raw):
        raise ValueError("api_root must not contain control characters")
    parts = urllib.parse.urlsplit(raw)
    if parts.scheme != "https":
        raise ValueError("api_root must use https")
    if not parts.hostname:
        raise ValueError("api_root must name a host")
    if parts.username or parts.password:
        raise ValueError("api_root must not embed credentials")
    if parts.query or parts.fragment:
        raise ValueError("api_root must not carry a query or a fragment")
    if "\\" in parts.path or ".." in parts.path.split("/"):
        raise ValueError("api_root must not traverse the path")
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("api_root port is not a number") from exc
    if port is not None and not 0 < port < 65536:
        raise ValueError("api_root port is out of range")
    return raw


def _valid_ref(ref: str) -> bool:
    return bool(_REF_RE.match(ref)) and ".." not in ref.split("/")


def _valid_request(owner_repo: str, commit: str) -> bool:
    return bool(_OWNER_REPO_RE.match(owner_repo) and _HEX40_RE.match(commit))


def _load_json(body: bytes | str) -> tuple[Any, str]:
    if isinstance(body, str):
        raw: bytes = body.encode("utf-8", "replace")
    elif isinstance(body, (bytes, bytearray)):
        raw = bytes(body)
    else:
        return {}, "invalid-response (body type)"
    try:
        return json.loads(raw.decode("utf-8")), ""
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}, "invalid-response (json)"


def _decode_json(body: bytes | str) -> tuple[dict[str, Any], str]:
    payload, error = _load_json(body)
    if error:
        return {}, error
    if not isinstance(payload, dict):
        return {}, "invalid-response (json object)"
    return payload, ""
