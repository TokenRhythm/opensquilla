"""Injectable GitHub transport skeleton (phase A, offline).

The transport is pure plumbing around a caller-provided ``http_get``:
without one every fetch reports ``unreachable`` and no I/O happens.  These
tests drive it with an in-memory fake, then feed the same callables into
``TapSource`` / ``AgencyAgentsSource`` to prove the injection seam works
end-to-end without touching the network.
"""

from __future__ import annotations

import base64
import inspect
import json
import re

from opensquilla.market import read_surface
from opensquilla.market.contracts import ArtifactMode
from opensquilla.market.sources import (
    AgencyAgentsSource,
    BundledSource,
    GitHubTransport,
    SkillPackSource,
    TapSource,
)

COMMIT = "f" * 40
API = "https://api.github.com"
UI_BLOB = "a" * 40
BACKEND_BLOB = "b" * 40


def _tree_url(owner_repo: str = "acme/personas") -> str:
    return f"{API}/repos/{owner_repo}/git/trees/{COMMIT}?recursive=1"


def _blob_url(blob: str, owner_repo: str = "acme/personas") -> str:
    return f"{API}/repos/{owner_repo}/git/blobs/{blob}"


def _blob_body(text: str) -> bytes:
    payload = {
        "encoding": "base64",
        "content": base64.b64encode(text.encode("utf-8")).decode("ascii"),
    }
    return json.dumps(payload).encode("utf-8")


class _FakeHttp:
    """Deterministic ``http_get`` that records every URL it was asked for."""

    def __init__(self, routes: dict[str, tuple[bytes, str]] | None = None) -> None:
        self.routes = routes or {}
        self.urls: list[str] = []

    def __call__(self, url: str) -> tuple[bytes, str]:
        self.urls.append(url)
        if url in self.routes:
            return self.routes[url]
        return b"", "http 404"

    def route_tree(
        self,
        entries: list[dict[str, object]],
        *,
        owner_repo: str = "acme/personas",
        truncated: bool = False,
    ):
        body = json.dumps({"tree": entries, "truncated": truncated}).encode("utf-8")
        self.routes[_tree_url(owner_repo)] = (body, "")
        return self


def test_without_a_transport_every_fetch_is_unreachable_and_offline():
    transport = GitHubTransport()
    entries, error = transport.fetch_tree("acme/personas", COMMIT)
    assert entries == []
    assert error.startswith("unreachable")
    text, error = transport.fetch_blob("acme/personas", COMMIT, UI_BLOB)
    assert text == ""
    assert error.startswith("unreachable")


def test_constructor_does_no_io():
    http = _FakeHttp()
    GitHubTransport(http_get=http)
    assert http.urls == []


def test_invalid_owner_repo_or_commit_never_reaches_the_wire():
    http = _FakeHttp()
    transport = GitHubTransport(http_get=http)
    assert transport.fetch_tree("just-a-name", COMMIT) == ([], "invalid-request")
    assert transport.fetch_tree("acme/personas", "deadbeef") == ([], "invalid-request")
    assert transport.fetch_blob("acme/personas", COMMIT, "not-a-sha") == ("", "invalid-request")
    assert http.urls == []


def test_tree_fetch_filters_non_blobs_and_sorts_paths():
    http = _FakeHttp().route_tree(
        [
            {"path": "engineering/backend.md", "type": "blob", "sha": BACKEND_BLOB},
            {"path": "design", "type": "tree", "sha": "c" * 40},
            {"path": "design/ui.md", "type": "blob", "sha": UI_BLOB},
            {"path": "broken.md", "type": "blob", "sha": "not-a-sha"},
        ]
    )
    transport = GitHubTransport(http_get=http)
    entries, error = transport.fetch_tree("acme/personas", COMMIT)
    assert error == ""
    assert entries == [
        ("design/ui.md", UI_BLOB),
        ("engineering/backend.md", BACKEND_BLOB),
    ]
    assert http.urls == [_tree_url()]


def test_truncated_tree_fails_loudly_instead_of_dropping_personas():
    http = _FakeHttp().route_tree(
        [{"path": "design/ui.md", "type": "blob", "sha": UI_BLOB}], truncated=True
    )
    entries, error = GitHubTransport(http_get=http).fetch_tree("acme/personas", COMMIT)
    assert entries == []
    assert "truncated" in error


def test_malformed_tree_json_is_an_error_not_an_exception():
    http = _FakeHttp({_tree_url(): (b"<html>not json</html>", "")})
    entries, error = GitHubTransport(http_get=http).fetch_tree("acme/personas", COMMIT)
    assert entries == []
    assert error.startswith("invalid-response")


def test_blob_fetch_decodes_base64_and_uses_the_pinned_url():
    http = _FakeHttp({_blob_url(UI_BLOB): (_blob_body("# UI\nbody\n"), "")})
    transport = GitHubTransport(http_get=http)
    text, error = transport.fetch_blob("acme/personas", COMMIT, UI_BLOB)
    assert error == ""
    assert text == "# UI\nbody\n"
    assert http.urls == [_blob_url(UI_BLOB)]


def test_blob_errors_are_reported():
    bad_base64 = json.dumps({"encoding": "base64", "content": "***"}).encode("utf-8")
    wrong_encoding = json.dumps({"encoding": "utf-8", "content": "x"}).encode("utf-8")
    not_utf8 = json.dumps(
        {"encoding": "base64", "content": base64.b64encode(b"\xff\xfe").decode()}
    ).encode("utf-8")
    transport = GitHubTransport(
        http_get=_FakeHttp(
            {
                _blob_url(UI_BLOB): (bad_base64, ""),
                _blob_url(BACKEND_BLOB): (wrong_encoding, ""),
                _blob_url("c" * 40): (not_utf8, ""),
            }
        )
    )
    assert transport.fetch_blob("acme/personas", COMMIT, UI_BLOB)[0] == ""
    assert "invalid-response" in transport.fetch_blob("acme/personas", COMMIT, BACKEND_BLOB)[1]
    assert "utf-8" in transport.fetch_blob("acme/personas", COMMIT, "c" * 40)[1]


def test_custom_api_root_is_honoured():
    http = _FakeHttp()
    transport = GitHubTransport(http_get=http, api_root="https://ghe.example/api/v3/")
    transport.fetch_tree("acme/personas", COMMIT)
    assert http.urls == [
        f"https://ghe.example/api/v3/repos/acme/personas/git/trees/{COMMIT}?recursive=1"
    ]


def test_transport_feeds_tap_source_without_fetching_blobs():
    http = _FakeHttp().route_tree(
        [
            {"path": "skills/alpha/SKILL.md", "type": "blob", "sha": UI_BLOB},
            {"path": "skills/beta/plugin.json", "type": "blob", "sha": BACKEND_BLOB},
        ],
        owner_repo="acme/skills",
    )
    transport = GitHubTransport(http_get=http)
    tap = TapSource("acme/skills", commit=COMMIT, fetcher=transport.fetch_tree, granularity="file")
    result = tap.discover_result()
    assert result.ok and not result.partial
    assert [d.listing.id for d in result.drafts] == ["skill.alpha", "skill.beta"]
    for draft in result.drafts:
        assert draft.listing.artifact.mode is ArtifactMode.CITE
        assert draft.listing.artifact.ref.startswith(f"acme/skills@{COMMIT}:")
    # Tree only: cite-only listings never pull file bytes.
    assert http.urls == [_tree_url("acme/skills")]


def test_transport_feeds_agency_file_granularity_end_to_end():
    http = _FakeHttp().route_tree(
        [
            {"path": "design/ui-designer.md", "type": "blob", "sha": UI_BLOB},
            {"path": "products/crew.md", "type": "blob", "sha": BACKEND_BLOB},
        ]
    )
    http.routes[_blob_url(UI_BLOB)] = (
        _blob_body("---\nname: UI Designer\ndescription: designs\n---\n"),
        "",
    )
    http.routes[_blob_url(BACKEND_BLOB)] = (
        _blob_body("---\nname: Crew\ndescription: squad\nkind: team\n---\n"),
        "",
    )
    transport = GitHubTransport(http_get=http)
    source = AgencyAgentsSource(
        "acme/personas",
        commit=COMMIT,
        fetcher=transport.fetch_tree,
        blob_fetcher=transport.fetch_blob,
        granularity="file",
    )
    result = source.discover_result()
    assert result.ok and not result.partial
    assert sorted(d.listing.id for d in result.drafts) == ["expert.ui-designer", "team.crew"]
    by_id = {d.listing.id: d.listing for d in result.drafts}
    assert by_id["expert.ui-designer"].extra["division"] == "design"
    assert by_id["team.crew"].extra["division"] == "products"
    assert _blob_url(UI_BLOB) in http.urls
    assert _blob_url(BACKEND_BLOB) in http.urls


def test_default_surfaces_stay_closed():
    # 1. No new source joins the default surface: with an empty registry and
    #    no explicit roots/taps the default call is exactly the bundled tree.
    sources, unpinned = read_surface.configured_sources(registry={})
    assert unpinned == []
    assert [type(source) for source in sources] == [BundledSource]

    # 2. The opt-in adapters are not constructed by a caller-less invocation.
    assert read_surface.configured_sources(include_bundled=False, registry={}) == ([], [])

    # 3. The read surface does not import or reference any of the new pieces,
    #    so its default path and transport stance (`unresolvable_tap_fetcher`)
    #    are unchanged.
    source_text = inspect.getsource(read_surface)
    for name in ("AgencyAgentsSource", "SkillPackSource", "GitHubTransport"):
        assert name not in source_text
    fetched = read_surface.unresolvable_tap_fetcher("acme/personas", COMMIT)
    assert fetched == (
        [],
        "unreachable (no tap transport configured; SPEC-002 §4: surfaces inject)",
    )


def test_new_adapters_are_importable_without_side_effects():
    # Importing the module must not build a transport, register a source, or
    # read a filesystem root.
    transport = GitHubTransport()
    assert transport.api_root == API
    assert SkillPackSource().discover_result().ok is False
    with_owner = AgencyAgentsSource(
        "acme/personas", commit=COMMIT, fetcher=read_surface.unresolvable_tap_fetcher
    )
    assert with_owner.discover_result().ok is False
    assert re.fullmatch(r"[0-9a-f]{40}", COMMIT)
