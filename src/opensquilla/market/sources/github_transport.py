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
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from typing import Any, Callable

__all__ = ["GitHubTransport", "HttpGetter"]

HttpGetter = Callable[[str], tuple[bytes, str]]
"""``http_get(url) -> (body_bytes, error)``; an empty error means success."""

UNREACHABLE = (
    "unreachable (no github transport injected; SPEC-002 §4: surfaces inject)"
)

_OWNER_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_TREE_PATH = "/repos/{owner_repo}/git/trees/{commit}?recursive=1"
_BLOB_PATH = "/repos/{owner_repo}/git/blobs/{blob}"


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
        self.api_root = api_root.rstrip("/")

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
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            return "", "invalid-response (blob payload)"
        try:
            return raw.decode("utf-8-sig"), ""
        except UnicodeDecodeError:
            return "", "invalid-response (blob is not utf-8)"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _valid_request(owner_repo: str, commit: str) -> bool:
    return bool(_OWNER_REPO_RE.match(owner_repo) and _HEX40_RE.match(commit))


def _decode_json(body: bytes | str) -> tuple[dict[str, Any], str]:
    if isinstance(body, str):
        raw: bytes = body.encode("utf-8", "replace")
    elif isinstance(body, (bytes, bytearray)):
        raw = bytes(body)
    else:
        return {}, "invalid-response (body type)"
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}, "invalid-response (json)"
    if not isinstance(payload, dict):
        return {}, "invalid-response (json object)"
    return payload, ""
