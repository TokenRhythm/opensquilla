"""SPEC-006 §1/§3/§4 (t14): the read-only market surface.

Covers the new read module (``opensquilla.market.read_surface``), the CLI
commands ``index build / search / info / sources`` and the read-only RPC
methods ``market.search / market.info / market.sources`` plus the real
``market.index.build``.  All runs are offline: tmp homes, synthetic corpora
and an injected tap fetcher -- no gateway boot, no network (SPEC-006 §4).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from typer.testing import CliRunner  # noqa: E402

from opensquilla.cli.market_cmd import market_app  # noqa: E402
from opensquilla.gateway.rpc import RpcContext  # noqa: E402
from opensquilla.gateway import rpc_market  # noqa: E402
from opensquilla.market import contracts, read_surface  # noqa: E402
from opensquilla.market.contracts import Listing  # noqa: E402

from test_spec_004 import SAFE_SKILL, skill_listing, write_index  # noqa: E402

CORPUS = Path(__file__).parent / "fixtures" / "corpus"
_STAMP = "2026-11-17T00:00:00Z"


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A tmp market home for both env homes the surfaces consult."""

    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(tmp_path))
    return tmp_path


def _catalog_with(listings: list[Listing], *, shards: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": 1,
        "generated_at": _STAMP,
        "builder": "spec-test/t14",
        "catalog_id": "t14.example-market",
        "listings": len(listings),
        "shards": shards or [],
        "signature": None,
        "listings_inline": [item.to_payload() for item in listings],
    }
    return payload


# ---------------------------------------------------------------------------
# load_catalog / search
# ---------------------------------------------------------------------------


def test_search_requires_built_index(home: Path) -> None:
    result = read_surface.search_listings("anything")
    assert result.success is False
    assert [item.code for item in result.diagnostics] == ["MARKET_INDEX_UNAVAILABLE"]


def test_search_reads_inline_and_shards(home: Path) -> None:
    files = {"SKILL.md": SAFE_SKILL}
    inline = skill_listing(sha256="0" * 64)
    shard_listing = json.loads(json.dumps(inline.to_payload()))
    shard_listing["id"] = "skill.from-shard"
    shard_listing["name"] = "Shard Skill"
    # SPEC-001 §3: a catalog stores entries inline OR in shards, never mixed
    # (the contract cross-checks listings against the inline length when
    # listings_inline is present).  Two shards, one entry each.
    skill_shard = {"kind": "skill", "count": 1, "listings": [inline.to_payload()]}
    expert_shard = {"kind": "skill", "count": 1, "listings": [shard_listing]}
    skill_bytes = json.dumps(skill_shard).encode("utf-8")
    expert_bytes = json.dumps(expert_shard).encode("utf-8")
    index_dir = home / "market" / "index"
    index_dir.mkdir(parents=True)
    (index_dir / "skill.a.shard.json").write_bytes(skill_bytes)
    (index_dir / "skill.b.shard.json").write_bytes(expert_bytes)
    catalog = {
        "schema_version": 1,
        "generated_at": _STAMP,
        "builder": "spec-test/t14",
        "catalog_id": "t14.example-market",
        "listings": 2,
        "shards": [
            {
                "kind": "skill",
                "path": "skill.a.shard.json",
                "sha256": hashlib.sha256(skill_bytes).hexdigest(),
                "count": 1,
            },
            {
                "kind": "skill",
                "path": "skill.b.shard.json",
                "sha256": hashlib.sha256(expert_bytes).hexdigest(),
                "count": 1,
            },
        ],
        "signature": None,
    }
    (index_dir / "catalog.json").write_text(
        json.dumps(catalog, ensure_ascii=False), encoding="utf-8"
    )
    result = read_surface.search_listings("shard")
    assert result.success is True, [d.code for d in result.diagnostics]
    assert [row["id"] for row in result.data] == ["skill.from-shard"]
    everything = read_surface.search_listings("")
    assert everything.total == 2  # both shards visible


def test_search_missing_shard_is_warning_not_failure(home: Path) -> None:
    inline = skill_listing(sha256="0" * 64)
    index_dir = home / "market" / "index"
    index_dir.mkdir(parents=True)
    catalog = _catalog_with(
        [inline],
        shards=[
            {"kind": "skill", "path": "gone.shard.json", "sha256": "a" * 64, "count": 3}
        ],
    )
    catalog["listings"] = 1
    catalog["listings_inline"] = [inline.to_payload()]
    (index_dir / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    result = read_surface.search_listings("")
    assert result.success is True
    codes = [item.code for item in result.diagnostics]
    assert "MARKET_SHARD_MISSING" in codes
    # The missing shard's declared rows are unreachable — the visible count
    # is what the search actually read, and the warning names the gap (T6).
    assert result.total == 1


def test_search_is_substring_casefold_over_name_tags_summary(home: Path) -> None:
    listings = []
    for name, tags in (("Alpha Coder", ["write"]), ("beta", ["ALPHA-token"]), ("gamma", [])):
        payload = skill_listing(sha256="0" * 64).to_payload()
        payload["id"] = f"skill.{name.split()[0].lower()}"
        payload["name"] = name
        payload["tags"] = tags
        listings.append(Listing.from_payload(payload))
    write_index(home, listings)
    assert [r["id"] for r in read_surface.search_listings("ALPHA").data] == [
        "skill.alpha",
        "skill.beta",
    ]  # name + tag hit, case-folded
    assert read_surface.search_listings("coder").total == 1  # name
    # summary carries the SAFE_SKILL description words; make sure it searched:
    assert read_surface.search_listings(listings[0].summary[:8]).total >= 1


def test_search_stable_order_and_limit_plus_total(home: Path) -> None:
    listings = []
    for index in range(60):
        payload = skill_listing(sha256="0" * 64).to_payload()
        payload["id"] = f"skill.item-{index:02d}"
        payload["name"] = "Findable Widget"
        listings.append(Listing.from_payload(payload))
    write_index(home, listings)
    first = read_surface.search_listings("findable")
    assert first.total == 60
    assert len(first.data) == read_surface.SEARCH_LIMIT_DEFAULT  # SPEC-005 T7: 50
    ids = [row["id"] for row in first.data]
    assert ids == sorted(ids)  # id-stable order (SPEC-006 §1)
    again = read_surface.search_listings("findable")
    assert [row["id"] for row in again.data] == ids  # deterministic
    capped = read_surface.search_listings("findable", limit=5)
    assert len(capped.data) == 5 and capped.total == 60


def test_search_kind_filter(home: Path) -> None:
    expert = json.loads(json.dumps(skill_listing(sha256="0" * 64).to_payload()))
    expert.update({"id": "expert.guru", "kind": "expert", "name": "Guru"})
    listings = [Listing.from_payload(expert), skill_listing(sha256="0" * 64)]
    write_index(home, listings)
    assert read_surface.search_listings("guru", kind="expert").total == 1
    assert read_surface.search_listings("guru", kind="skill").total == 0
    bad = read_surface.search_listings("guru", kind="bogus")
    assert bad.success is False
    assert [item.code for item in bad.diagnostics] == ["SEARCH_KIND_INVALID"]


# ---------------------------------------------------------------------------
# info
# ---------------------------------------------------------------------------


def test_info_returns_raw_entry_plus_markers(home: Path) -> None:
    from opensquilla.market.transaction import compute_bundle_tree_sha256

    files = {"SKILL.md": SAFE_SKILL}
    listing = skill_listing(sha256=compute_bundle_tree_sha256(files))
    write_index(home, [listing])
    result = read_surface.info_listing("demo.skill")
    assert result.success is True
    assert result.item["id"] == "demo.skill"  # I3: raw listing content
    extra = result.data[0]
    assert extra["installable"] is True
    # cite artifact (octo/demo@...): resolves through the github source.
    assert extra["sourceResolution"]["source"] == "github"
    assert extra["sourceResolution"]["digestMode"] == "tree"
    assert extra["sourceResolution"]["revision"] == "a" * 40


def test_info_risk_markers_and_high_risk(home: Path) -> None:
    payload = skill_listing(sha256="0" * 64).to_payload()
    payload["risk"] = {"level": "high", "capabilities": ["fs:read"]}
    payload["extra"] = {"visibility": "private"}
    write_index(home, [Listing.from_payload(payload)])
    extra = read_surface.info_listing("demo.skill").data[0]
    assert "T1:risk-level-high" in extra["riskMarkers"]
    assert "T1:visibility" in extra["riskMarkers"]


def test_info_unknown_listing(home: Path) -> None:
    write_index(home, [])
    result = read_surface.info_listing("nope")
    assert result.success is False
    assert [item.code for item in result.diagnostics] == ["LISTING_NOT_FOUND"]


# ---------------------------------------------------------------------------
# index build (real builder over the t13 adapters)
# ---------------------------------------------------------------------------


def _stub_tap_fetcher(owner_repo: str, commit: str) -> tuple[list[tuple[str, str]], str]:
    return [(f"skills/{owner_repo.split('/')[1]}-one/SKILL.md", "b" * 40)], ""


def test_build_index_writes_catalog_and_audits(home: Path) -> None:
    result = read_surface.build_index(
        source_roots=[str(CORPUS)], generated_at=_STAMP, out_dir=home / "idx"
    )
    assert result.success is True, result.message
    assert (home / "idx" / "catalog.json").is_file()
    assert (home / "idx" / "audit" / "local-corpus.audit.json").is_file()
    assert result.item["kept"] > 0
    catalog = json.loads((home / "idx" / "catalog.json").read_text(encoding="utf-8"))
    assert catalog["generated_at"] == _STAMP
    assert catalog["builder"] == read_surface.BUILDER
    # SPEC-001 self-check: the snapshot re-parses through the contract model.
    parsed, diags = contracts.Catalog.try_from_payload(catalog)
    assert parsed is not None and not [d for d in diags if d.blocking]


def test_build_index_catalog_passes_repo_spec_lint(home: Path) -> None:
    result = read_surface.build_index(
        source_roots=[str(CORPUS)], generated_at=_STAMP, out_dir=home / "idx"
    )
    assert result.success is True
    lint = subprocess.run(
        [sys.executable, str(REPO_ROOT / "_tools" / "spec_lint.py"),
         str(home / "idx" / "catalog.json"), "--quiet"],
        capture_output=True, text=True,
    )
    assert lint.returncode == 0, lint.stdout + lint.stderr


def test_build_index_partial_when_one_source_fails(home: Path) -> None:
    ghost = home / "does-not-exist"
    result = read_surface.build_index(
        source_roots=[str(CORPUS), str(ghost)], generated_at=_STAMP, out_dir=home / "idx"
    )
    assert result.success is True
    assert result.partial is True
    assert "local:does-not-exist" in result.item["failedSources"]
    assert "partial" in result.message
    assert (home / "idx" / "catalog.json").is_file()  # snapshot shipped


def test_build_index_refuses_when_every_source_fails(home: Path) -> None:
    result = read_surface.build_index(
        source_roots=[str(home / "ghost")],
        include_bundled=False,
        registry={},
        out_dir=home / "idx",
    )
    assert result.success is False
    assert "failed" in result.message
    assert not (home / "idx" / "catalog.json").exists()  # previous index untouched


def test_build_index_zero_sources_refuses(home: Path) -> None:
    result = read_surface.build_index(include_bundled=False, registry={}, out_dir=home / "idx")
    assert result.success is False
    assert "nothing to build" in result.message.lower()


def test_build_index_unpinned_tap_is_partial_not_silent(home: Path) -> None:
    # SPEC-001 I4: a cite needs the exact commit. A tap registered without a
    # pin cannot resolve, so it must show up as a failed source — never as a
    # silently-empty success.  With a healthy source alongside, the snapshot
    # ships and the report stays partial (SPEC-002 §4).
    result = read_surface.build_index(
        source_roots=[str(CORPUS)],
        registry={"tap": {"acme/pack": {"commit": ""}}},
        tap_fetcher=_stub_tap_fetcher,
        include_bundled=False,
        out_dir=home / "idx",
        generated_at=_STAMP,
    )
    assert result.success is True and result.partial is True
    assert "tap:acme/pack" in result.item["failedSources"]
    assert "tap:acme/pack" in [item.path for item in result.diagnostics]


def test_build_index_only_unpinned_tap_refuses(home: Path) -> None:
    # kept==0 with a failure => refuse (I5/L-BROKEN): never disguise a broken
    # configuration as a valid empty snapshot.
    result = read_surface.build_index(
        registry={"tap": {"acme/pack": {"commit": ""}}},
        tap_fetcher=_stub_tap_fetcher,
        include_bundled=False,
        # This test is about the *named* registry tap only: the default pinned
        # Anthropic corpus would otherwise keep the build alive and mask it.
        include_default_taps=False,
        out_dir=home / "idx",
        generated_at=_STAMP,
    )
    assert result.success is False
    assert result.partial is True
    assert "tap:acme/pack" in result.message
    assert not (home / "idx" / "catalog.json").exists()  # previous index untouched


def test_build_index_pinned_tap_lands_cite_listings(home: Path) -> None:
    result = read_surface.build_index(
        registry={"tap": {"acme/pack": {"commit": "c" * 40}}},
        tap_fetcher=_stub_tap_fetcher,
        include_bundled=False,
        out_dir=home / "idx",
        generated_at=_STAMP,
    )
    assert result.success is True and result.partial is False
    _cat, listings, _d, failure = read_surface.load_catalog(home / "idx" / "catalog.json")
    assert failure is None
    assert listings and all(item.source.adapter.value == "tap" for item in listings)
    # Search sees the tap rows now.
    found = read_surface.search_listings("pack", catalog_path=home / "idx" / "catalog.json")
    assert found.total >= 1


def test_browse_full_corpus_under_500ms(home: Path) -> None:
    # SPEC-005 TC7 (rough dev-machine line): full-corpus build + search loop.
    import time

    build = read_surface.build_index(
        source_roots=[str(CORPUS)], generated_at=_STAMP, out_dir=home / "idx"
    )
    assert build.success is True
    started = time.perf_counter()
    result = read_surface.search_listings("", catalog_path=home / "idx" / "catalog.json")
    elapsed = time.perf_counter() - started
    assert result.success is True and result.total > 300
    assert elapsed < 0.5, f"browse took {elapsed:.3f}s"


# ---------------------------------------------------------------------------
# source registry (--add-tap) + sources report
# ---------------------------------------------------------------------------


def test_register_tap_creates_and_merges_registry(home: Path) -> None:
    path = read_surface.register_tap("acme/pack")
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["tap"]["acme/pack"] == {"commit": ""}
    read_surface.register_tap("other/pack", commit="d" * 40)
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert set(payload["tap"]) == {"acme/pack", "other/pack"}
    read_surface.register_tap("acme/pack", commit="e" * 40)  # idempotent update
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["tap"]["acme/pack"]["commit"] == "e" * 40
    with pytest.raises(ValueError):
        read_surface.register_tap("not-a-repo")
    with pytest.raises(ValueError):
        read_surface.register_tap("acme/pack", commit="short")


def test_sources_report_lists_registered_entries(home: Path) -> None:
    read_surface.register_tap("acme/pack", commit="f" * 40)
    local_root = home / "corpus2"
    local_root.mkdir()
    registry = {
        "local": {"mine": {"root": str(local_root)}},
        "tap": {"acme/pack": {"commit": "f" * 40}},
    }
    result = read_surface.sources_report(
        catalog_path=home / "market" / "index" / "catalog.json", registry=registry
    )
    assert result.success is True
    ids = [row["id"] for row in result.data]
    assert "bundled" in ids and "local:mine" in ids and "tap:acme/pack" in ids
    assert result.item["lastBuild"] == ""
    codes = [item.code for item in result.diagnostics]
    assert "MARKET_INDEX_UNAVAILABLE" in codes  # warning: never built yet
    row = [r for r in result.data if r["adapter"] == "tap"][0]
    assert row["available"] is True  # pinned commit


def test_sources_report_reads_last_build_from_catalog(home: Path) -> None:
    build = read_surface.build_index(
        source_roots=[str(CORPUS)], generated_at=_STAMP, out_dir=home / "market" / "index"
    )
    assert build.success is True
    result = read_surface.sources_report(registry={})
    assert result.item["lastBuild"] == _STAMP
    assert result.item["listings"] == build.item["kept"]
    assert result.item["builder"] == read_surface.BUILDER


# ---------------------------------------------------------------------------
# CLI (SPEC-006 §1/§3) — in-process, tmp home
# ---------------------------------------------------------------------------


def _run(args: list[str]):
    return CliRunner().invoke(market_app, args)


def test_cli_index_build_then_search_info_sources(home: Path) -> None:
    result = _run(
        ["index", "build", "--source", str(CORPUS), "--out", str(home / "idx"), "--json"]
    )
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["ok"] is True
    assert envelope["data"]["message"].startswith("excluded=")

    # default --out is <home>/market/index; build there for the query cmds:
    result = _run(["index", "build", "--source", str(CORPUS), "--json"])
    assert result.exit_code == 0
    search = _run(["search", "expert", "--json"])
    assert search.exit_code == 0
    body = json.loads(search.output)["data"]
    assert body["total"] >= 1
    assert len(body["data"]) <= 50
    listing_id = body["data"][0]["id"]
    info = _run(["info", listing_id, "--json"])
    assert info.exit_code == 0
    info_body = json.loads(info.output)["data"]
    assert info_body["item"]["id"] == listing_id
    assert "riskMarkers" in info_body["data"][0]
    sources = _run(["sources", "--json"])
    assert sources.exit_code == 0
    assert json.loads(sources.output)["data"]["item"]["lastBuild"]

    human = _run(["search", "expert"])
    assert human.exit_code == 0
    assert listing_id in human.output

    miss = _run(["info", "skill.not-there", "--json"])
    assert miss.exit_code == 2
    assert json.loads(miss.output)["data"]["diagnostics"][0]["code"] == "LISTING_NOT_FOUND"


def test_cli_search_no_index_exit_two(home: Path) -> None:
    result = _run(["search", "anything", "--json"])
    assert result.exit_code == 2
    envelope = json.loads(result.output)
    assert envelope["ok"] is False
    assert envelope["data"]["diagnostics"][0]["code"] == "MARKET_INDEX_UNAVAILABLE"


def test_cli_add_tap_registers_and_reports(home: Path) -> None:
    # Unpinned --add-tap: registered (commit "" per SPEC-006 — pin comes from
    # the user later) but unresolvable now, so the build is partial and names
    # the failing source (T6 in the human output too).
    result = _run(["index", "build", "--add-tap", "acme/pack", "--json"])
    assert result.exit_code == 0, result.output
    envelope = json.loads(result.output)
    assert envelope["ok"] is True
    assert envelope["data"]["partial"] is True
    assert "tap:acme/pack" in envelope["data"]["item"]["failedSources"]
    registry = json.loads((home / "market" / "sources.json").read_text(encoding="utf-8"))
    assert registry["tap"]["acme/pack"] == {"commit": ""}
    human = _run(["sources"])
    assert human.exit_code == 0
    assert "tap:acme/pack" in human.output


def test_cli_add_tap_bad_repo_usage_exit(home: Path) -> None:
    result = _run(["index", "build", "--add-tap", "nonsense"])
    assert result.exit_code == 1


def test_cli_search_kind_option(home: Path) -> None:
    _run(["index", "build", "--source", str(CORPUS), "--json"])
    skills = _run(["search", "", "--kind", "skill", "--json"])
    assert skills.exit_code == 0
    assert all(row["kind"] == "skill" for row in json.loads(skills.output)["data"]["data"])
    bogus = _run(["search", "", "--kind", "nope", "--json"])
    assert bogus.exit_code == 2


# ---------------------------------------------------------------------------
# RPC (SPEC-006 §2) — envelope + scopes, offline via ctx.market_home
# ---------------------------------------------------------------------------


def test_rpc_read_methods_registered_with_read_scope() -> None:
    from opensquilla.gateway.rpc import get_dispatcher
    from opensquilla.gateway.scopes import resolve_required_scope

    methods = get_dispatcher()._methods
    for name in ("market.search", "market.info", "market.sources"):
        assert methods[name].required_scope == "operator.read"
        assert resolve_required_scope(name) == "operator.read"
    assert methods["market.index.build"].required_scope == "operator.admin"


def _ctx_with_index(home: Path) -> RpcContext:
    build = read_surface.build_index(
        source_roots=[str(CORPUS)],
        generated_at=_STAMP,
        out_dir=home / "market" / "index",
        include_bundled=False,
    )
    assert build.success is True
    ctx = RpcContext(conn_id="t14")
    ctx.market_home = home  # type: ignore[attr-defined]
    return ctx


def test_rpc_search_info_sources_envelopes(tmp_path: Path) -> None:
    ctx = _ctx_with_index(tmp_path)
    search = asyncio.run(rpc_market.market_search({"query": "expert"}, ctx))
    assert search["ok"] is True
    assert search["data"]["total"] >= 1
    assert len(search["data"]["data"]) <= 50
    listing_id = search["data"]["data"][0]["id"]
    info = asyncio.run(rpc_market.market_info({"listingId": listing_id}, ctx))
    assert info["ok"] is True
    assert info["data"]["item"]["id"] == listing_id
    sources = asyncio.run(rpc_market.market_sources({}, ctx))
    assert sources["ok"] is True
    assert sources["data"]["item"]["lastBuild"] == _STAMP
    miss = asyncio.run(rpc_market.market_info({"listingId": "nope"}, ctx))
    assert miss["ok"] is False
    assert miss["data"]["diagnostics"][0]["code"] == "LISTING_NOT_FOUND"
    with pytest.raises(ValueError):
        asyncio.run(rpc_market.market_info({}, ctx))


def test_rpc_index_build_with_sources_and_tap_fetcher(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Both env homes go to tmp: with no outDir param the handler defaults the
    # output to <home>/market/index, and the home must be the tmp one.
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(tmp_path))
    ctx = RpcContext(conn_id="t14")
    ctx.market_home = tmp_path  # type: ignore[attr-defined]
    ctx.market_registry = {"tap": {"acme/pack": {"commit": "c" * 40}}}  # type: ignore[attr-defined]
    ctx.market_tap_fetcher = _stub_tap_fetcher  # type: ignore[attr-defined]
    envelope = asyncio.run(
        rpc_market.market_index_build(
            {"sources": [str(CORPUS)], "generatedAt": _STAMP, "includeBundled": False},
            ctx,
        )
    )
    assert envelope["ok"] is True, envelope
    catalog_path = tmp_path / "market" / "index" / "catalog.json"
    assert catalog_path.is_file(), envelope["data"]
    assert envelope["data"]["message"].startswith("excluded=")
    # and the fresh index answers search over the same ctx — both the corpus
    # rows and the pinned-tap rows are visible:
    found = asyncio.run(rpc_market.market_search({"query": ""}, ctx))
    assert found["ok"] is True and found["data"]["total"] > 300
    tap_rows = asyncio.run(rpc_market.market_search({"query": "acme"}, ctx))
    assert tap_rows["data"]["total"] >= 1


def test_rpc_index_build_zero_still_not_wired(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Isolate from the real user home: the refusal branch reads the registry
    # at <home>/market/sources.json when no ctx seam is present.
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    monkeypatch.setenv("OPEN_SQUILLA_HOME", str(tmp_path))
    ctx = RpcContext(conn_id="t14")
    ctx.market_home = tmp_path  # type: ignore[attr-defined]
    envelope = asyncio.run(rpc_market.market_index_build({}, ctx))
    assert envelope["ok"] is False
    assert "not wired" in envelope["data"]["message"].lower()
    assert not (tmp_path / "market" / "index" / "catalog.json").exists()
