"""Offline Linkee snapshot tests: registry, CLI, default-off wiring, payload.

Hermetic by construction: the network seam is the injected ``fetcher`` (or
``_default_linkee_fetcher`` monkeypatched to a fake), and every test points
both market homes at ``tmp_path``.  Nothing here reads the real user home,
touches a socket, or enumerates Linkee capabilities.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from opensquilla.cli.market_cmd import market_app
from opensquilla.market import contracts, read_surface
from opensquilla.market.sources import linkee, linkee_http

UUID = "6f1c2b3a-1111-4222-8333-944455556666"
UUID2 = "7a2d3c4b-2222-4333-8444-955566667777"
STAMP = "2026-12-04T00:00:00Z"


def _home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(tmp_path))
    return tmp_path


def _run(args: list[str]) -> Any:
    return CliRunner().invoke(market_app, args)


def _snapshot(**overrides: Any) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "uuid": UUID,
        "locale": "zh-CN",
        "fetchedAt": STAMP,
        "name": "AI Research Radar",
        "summary": "Tracks new AI research.",
        "description": "Longer text.",
        "version": "1.0.2",
        "tags": ["成长", "查询"],
        "category": "research",
        "author": "Linkee",
        "homepage": f"https://linkee.ac.cn/capabilities/{UUID}",
        "i18n": {
            "zh-CN": {"name": "AI 研究雷达", "summary": "追踪 AI 研究。"},
            "en": {"name": "AI Research Radar", "summary": "Tracks new AI research."},
        },
        "missingFields": [],
    }
    snapshot.update(overrides)
    return snapshot


def _fetcher(snapshot: dict[str, Any] | None = None, error: str = ""):
    calls: list[tuple[str, str]] = []

    def fetch(uuid: str, locale: str) -> tuple[dict[str, Any] | None, str]:
        calls.append((uuid, locale))
        return (snapshot if snapshot is not None else _snapshot()), error

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


# ---------------------------------------------------------------------------
# registry: register_linkee / remove_linkee
# ---------------------------------------------------------------------------


def test_register_linkee_writes_one_snapshot_and_keeps_other_tables(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    path = read_surface.market_sources_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"tap": {"acme/skills": {"commit": "a" * 40}}}), encoding="utf-8"
    )
    fetch = _fetcher()

    written = read_surface.register_linkee(
        f"https://linkee.ac.cn/capabilities/{UUID}", fetcher=fetch
    )

    assert written == path
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["tap"] == {"acme/skills": {"commit": "a" * 40}}
    entry = payload["linkee"][UUID]
    assert entry["uuid"] == UUID
    assert entry["locale"] == "zh-CN"
    assert entry["name"] == "AI Research Radar"
    assert fetch.calls == [(UUID, "zh-CN")]  # type: ignore[attr-defined]


def test_register_linkee_is_idempotent_and_replaces_only_that_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    first = _fetcher(_snapshot(name="First name"))
    read_surface.register_linkee(UUID, fetcher=first)
    second = _fetcher(_snapshot(name="Second name"), )
    read_surface.register_linkee(UUID, locale="en-US", fetcher=second)

    payload = json.loads(read_surface.market_sources_path().read_text(encoding="utf-8"))
    assert list(payload["linkee"]) == [UUID]
    assert payload["linkee"][UUID]["name"] == "Second name"
    assert payload["linkee"][UUID]["locale"] == "en-US"
    assert second.calls == [(UUID, "en-US")]  # type: ignore[attr-defined]


def test_register_linkee_fetch_failure_writes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    path = read_surface.market_sources_path()

    with pytest.raises(ValueError, match="http-404"):
        read_surface.register_linkee(UUID, fetcher=_fetcher(error="http-404 (not found)"))

    assert not path.exists()


def test_register_linkee_rejects_non_skill_capability_without_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Linkee capability that is not a skill must never be stored as one."""

    _home(tmp_path, monkeypatch)
    path = read_surface.market_sources_path()

    def fetch(_uuid: str, _locale: str) -> tuple[dict[str, Any] | None, str]:
        return linkee_http.normalize_detail(
            {"kind": "plugin", "name": "Not a skill", "summary": "A plugin."}, UUID
        )

    with pytest.raises(ValueError, match=r"invalid-kind \(expected skill\)"):
        read_surface.register_linkee(UUID, fetcher=fetch)

    assert not path.exists()


def test_register_linkee_unexpected_fetcher_error_is_wrapped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)

    def boom(_uuid: str, _locale: str):
        raise RuntimeError("socket exploded")

    with pytest.raises(ValueError, match="unexpected RuntimeError"):
        read_surface.register_linkee(UUID, fetcher=boom)


def test_register_linkee_rejects_bad_reference_before_fetching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    fetch = _fetcher()

    with pytest.raises(ValueError, match="expects one Linkee UUID"):
        read_surface.register_linkee("not-a-uuid", fetcher=fetch)

    assert fetch.calls == []  # type: ignore[attr-defined]


def test_remove_linkee_removes_only_that_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    read_surface.register_linkee(UUID, fetcher=_fetcher())
    read_surface.register_linkee(UUID2, fetcher=_fetcher(_snapshot(uuid=UUID2, name="Other")))

    read_surface.remove_linkee(UUID)

    payload = json.loads(read_surface.market_sources_path().read_text(encoding="utf-8"))
    assert list(payload["linkee"]) == [UUID2]


def test_remove_unknown_linkee_does_not_rewrite_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    read_surface.register_linkee(UUID, fetcher=_fetcher())
    path = read_surface.market_sources_path()
    before = path.read_text(encoding="utf-8")

    with pytest.raises(ValueError, match="no Linkee entry registered"):
        read_surface.remove_linkee(UUID2)

    assert path.read_text(encoding="utf-8") == before


# ---------------------------------------------------------------------------
# CLI: add-linkee / remove-linkee / sources
# ---------------------------------------------------------------------------


def test_cli_add_and_remove_linkee_roundtrip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        read_surface, "_default_linkee_fetcher", _fetcher()
    )

    added = _run(["add-linkee", UUID, "--json"])
    assert added.exit_code == 0, added.stdout
    envelope = json.loads(added.stdout)
    assert envelope["ok"] is True
    assert envelope["ref"] == UUID

    report = _run(["sources", "--json"])
    assert report.exit_code == 0, report.stdout
    data = json.loads(report.stdout)["data"]
    rows = [row for row in data["data"] if row["adapter"] == "linkee"]
    assert rows and rows[0]["id"] == f"linkee:{UUID}"
    assert rows[0]["registered"] is True

    removed = _run(["remove-linkee", UUID, "--json"])
    assert removed.exit_code == 0, removed.stdout
    payload = json.loads(read_surface.market_sources_path().read_text(encoding="utf-8"))
    assert payload["linkee"] == {}


def test_cli_add_linkee_reports_bad_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(read_surface, "_default_linkee_fetcher", _fetcher())

    result = _run(["add-linkee", "http://linkee.ac.cn/capabilities/" + UUID])

    assert result.exit_code != 0
    assert "expects one Linkee UUID" in result.stdout + result.stderr


def test_cli_add_linkee_reports_fetch_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(
        read_surface, "_default_linkee_fetcher", _fetcher(error="http-429 (rate limited)")
    )

    result = _run(["add-linkee", UUID])

    assert result.exit_code != 0
    assert "http-429" in result.stdout + result.stderr


def test_cli_add_linkee_explains_the_metadata_only_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(read_surface, "_default_linkee_fetcher", _fetcher())

    result = _run(["add-linkee", UUID])

    assert result.exit_code == 0, result.stdout
    assert "metadata-only" in result.stdout
    assert "not installable" in result.stdout
    assert "license" in result.stdout


def test_cli_add_linkee_json_keeps_stdout_pure_and_notice_on_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _home(tmp_path, monkeypatch)
    monkeypatch.setattr(read_surface, "_default_linkee_fetcher", _fetcher())

    result = _run(["add-linkee", UUID, "--json"])

    assert result.exit_code == 0, result.stdout
    payload = json.loads(result.stdout)  # stdout must stay parseable
    assert payload["ok"] is True
    assert "metadata-only" not in result.stdout
    assert "not installable" in result.stderr


# ---------------------------------------------------------------------------
# default off: no registry entry means no LinkeeSource
# ---------------------------------------------------------------------------


def test_configured_sources_skips_linkee_when_registry_has_none() -> None:
    sources, _unresolved = read_surface.configured_sources(registry={}, include_bundled=False)

    assert [type(source).__name__ for source in sources] == []


def test_configured_sources_includes_linkee_only_when_registered() -> None:
    sources, _unresolved = read_surface.configured_sources(
        registry={"linkee": {UUID: _snapshot()}}, include_bundled=False
    )

    assert [type(source).__name__ for source in sources] == ["LinkeeSource"]
    assert sources[0].id == linkee.LINKEE_ADAPTER


def test_linkee_source_marks_unusable_snapshots() -> None:
    source = linkee.LinkeeSource({"not-a-uuid": {"name": "X"}, "_": "not-an-object"})

    result = source.discover_result()

    assert result.drafts == []
    assert result.audit == {"registered": 2, "listed": 0, "skipped": 2}
    assert {note.code for note in result.diagnostics} == {"LINKEE_SNAPSHOT_INVALID"}


# ---------------------------------------------------------------------------
# payload shape: contract fields, no artifact, one category fold
# ---------------------------------------------------------------------------


def test_payload_is_a_metadata_only_skill_listing() -> None:
    payload = linkee._payload_from_snapshot(UUID, _snapshot())

    assert payload["kind"] == "skill"
    assert payload["id"] == f"skill.linkee-{UUID}"
    assert payload["source"] == {
        "adapter": "cite",
        "identifier": f"linkee:{UUID}",
        "homepage": f"https://linkee.ac.cn/capabilities/{UUID}",
        "metadataOnly": True,
    }
    assert "artifact" not in payload
    assert payload["extra"]["category"] == "data-analysis"
    assert payload["extra"]["linkee"]["uuid"] == UUID
    assert payload["i18n"]["zh-CN"]["name"] == "AI 研究雷达"
    listing = contracts.Listing.from_payload(payload)
    assert listing.artifact is None
    assert listing.installable is False
    # Linkee citations have no install path: the read surface must keep the
    # install action hidden even though SkillHub metadata-only rows are
    # operationally installable.
    assert contracts.skillhub_slug(listing) is None
    assert contracts.is_operationally_installable(listing) is False
    info = read_surface.info_listing(listing.id, listings=[listing])
    assert info.data[0]["installable"] is False


def test_metadata_only_listing_round_trips_through_a_catalog() -> None:
    """The offline snapshot survives the catalog contract, so a build stays
    searchable without ever fabricating an installable artifact."""

    payload = linkee._payload_from_snapshot(UUID, _snapshot())
    catalog = contracts.Catalog.from_payload(
        {
            "schema_version": 1,
            "generated_at": "2026-12-04T00:00:00+00:00",
            "builder": "test/1.0",
            "catalog_id": "linkee-metadata-only",
            "listings": 1,
            "shards": [],
            "signature": None,
            "listings_inline": [payload],
        }
    )
    (listing,) = catalog.listings_inline
    assert listing.source.identifier == f"linkee:{UUID}"
    assert listing.source.extra["metadataOnly"] is True
    assert listing.installable is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("office", "office-efficiency"),
        ("文档处理", "office-efficiency"),
        ("coding", "dev-programming"),
        ("research", "data-analysis"),
        ("design", "design-media"),
        ("tools", "ai-agent"),
        ("", "91-Other"),
        (None, "91-Other"),
        ("情感", "91-Other"),
        ("marketplace", "91-Other"),
    ],
)
def test_payload_category_uses_the_shared_fold(raw: Any, expected: str) -> None:
    payload = linkee._payload_from_snapshot(UUID, _snapshot(category=raw))

    assert payload["extra"]["category"] == expected


def test_payload_never_guesses_a_package_url_from_source_url() -> None:
    payload = linkee._payload_from_snapshot(
        UUID, _snapshot(sourceUrl="https://example.com/package.zip")
    )

    assert payload["source"]["homepage"] == f"https://linkee.ac.cn/capabilities/{UUID}"
    assert "sourceUrl" not in json.dumps(payload)


def test_payload_keeps_missing_fields_for_the_partial_diagnostic() -> None:
    payload = linkee._payload_from_snapshot(
        UUID, _snapshot(missingFields=["version", "tags"], version="", tags=[])
    )

    assert payload["extra"]["linkee"]["missingFields"] == ["version", "tags"]
    assert payload["extra"]["category"] != ""


@pytest.mark.parametrize("raw", [123, {"version": True}, "version", None, 3.5])
def test_malformed_missing_fields_values_are_ignored(raw: Any) -> None:
    """A hand-edited snapshot with a bad missingFields value must not crash."""

    source = linkee.LinkeeSource({UUID: _snapshot(missingFields=raw)})

    result = source.discover_result()

    assert [d.listing.id for d in result.drafts] == [
        linkee.normalize_id("skill", f"linkee-{UUID}")
    ]
    assert result.diagnostics == []
    assert result.audit == {"registered": 1, "listed": 1, "skipped": 0}
    payload = linkee._payload_from_snapshot(UUID, _snapshot(missingFields=raw))
    assert payload["extra"]["linkee"]["missingFields"] == []


def test_payload_exception_is_a_diagnostic_and_other_entries_survive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One broken payload is reported and skipped; the source keeps going."""

    real_builder = linkee._payload_from_snapshot

    def build(uuid: str, snapshot: Any) -> dict[str, Any]:
        if uuid == UUID2:
            raise TypeError("'int' object is not iterable")
        return real_builder(uuid, snapshot)

    monkeypatch.setattr(linkee, "_payload_from_snapshot", build)
    source = linkee.LinkeeSource(
        {
            UUID: _snapshot(),
            UUID2: _snapshot(name="Second", summary="Second skill"),
            "not-a-uuid": {"name": "bad"},
        }
    )

    result = source.discover_result()

    assert [d.listing.id for d in result.drafts] == [
        linkee.normalize_id("skill", f"linkee-{UUID}")
    ]
    assert result.audit == {"registered": 3, "listed": 1, "skipped": 2}
    notes = [note for note in result.diagnostics if note.code == "LINKEE_SNAPSHOT_INVALID"]
    assert any("TypeError" in note.message and UUID2 in note.message for note in notes)
    assert any("not-a-uuid" in note.message for note in notes)


def test_audit_registered_equals_listed_plus_skipped_for_mixed_inputs() -> None:
    source = linkee.LinkeeSource(
        {
            UUID: _snapshot(),
            UUID2: _snapshot(name="Second", summary="Second skill"),
            "not-a-uuid": {"name": "bad"},
            "_": "not-an-object",
        }
    )

    result = source.discover_result()

    assert result.audit["registered"] == (
        result.audit["listed"] + result.audit["skipped"]
    )
    assert result.audit == {"registered": 4, "listed": 2, "skipped": 2}
