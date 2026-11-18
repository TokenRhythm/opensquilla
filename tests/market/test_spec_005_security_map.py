"""SPEC-005 §4 (t21-F2): every TC id maps to an executing test under its
literal SPEC name.

SPEC-005 §4 lists TC1–TC8 by id, not filename; the final review (F2) asked
for thin artifacts whose test names carry ``test_spec_005_tc<N>`` so the
security matrix is greppable end to end.  No assertion logic is duplicated:
each TC either re-invokes the existing implementation test (the real
evidence stays in one place) or, where no named test existed, asserts the
SPEC clause directly (TC3 scope table + the registry's live rejection; TC5
tamper visibility on a rebuilt index).

Offline throughout: tmp homes, synthetic corpora, an injected service — no
gateway boot, no network (SPEC-005 §4, SPEC-006 §4).
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from opensquilla.gateway.rpc import RpcContext, get_dispatcher  # noqa: E402
from opensquilla.gateway.scopes import authorize_call, resolve_required_scope  # noqa: E402
from opensquilla.market import read_surface  # noqa: E402
from opensquilla.market.contracts import Listing  # noqa: E402

import test_spec_004 as impl  # noqa: E402  (T2/T8/T6 + crash bodies)
import test_spec_006_readsurface as readsurface  # noqa: E402  (TC1/TC7 hosts)
from test_spec_006_readsurface import home  # noqa: E402,F401  (tmp-home fixture)
from test_spec_004 import (  # noqa: E402
    SAFE_SKILL,
    compute_bundle_tree_sha256,
    run,
    skill_listing,
    write_index,
)


# ---------------------------------------------------------------------------
# TC1 — a prompt-injection / high-risk listing is flagged while browsing
# (SPEC-005 §2.1: risk markers ride the browse and detail rows).
# Real evidence: test_spec_006_readsurface.test_info_risk_markers_and_high_risk.
# ---------------------------------------------------------------------------


def test_spec_005_tc1_prompt_injection_flagged_at_browse(home: Path) -> None:
    readsurface.test_info_risk_markers_and_high_risk(home)
    # The browse leg specifically: SPEC-006 §1 keeps search rows minimal
    # (no marker column), so the gate's browse-side marker rides the info
    # row of the same snapshot — a browser's detail click always names the
    # injection risk before an install is possible.
    files = {"SKILL.md": impl.DANGEROUS_SKILL}
    payload = skill_listing(sha256=compute_bundle_tree_sha256(files)).to_payload()
    payload["risk"] = {"level": "high", "capabilities": ["fs:read"]}
    write_index(home, [Listing.from_payload(payload)])
    result = read_surface.info_listing(
        "demo.skill", catalog_path=home / "market" / "index" / "catalog.json"
    )
    assert result.success is True
    row = next(item for item in result.data if "riskMarkers" in item)
    assert "T1:risk-level-high" in row["riskMarkers"]


# ---------------------------------------------------------------------------
# TC2 — sha256 mismatch between source bytes and the pinned listing digest
# is refused BEFORE any mutation (reject + audit).
# ---------------------------------------------------------------------------


def test_spec_005_tc2_digest_mismatch_refused_before_mutation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    impl.test_spec_004_t2_digest_mismatch_rejected_before_mutation(tmp_path, monkeypatch)


# ---------------------------------------------------------------------------
# TC3 — install/uninstall require operator.admin; a read-scoped principal
# cannot get through (scope table + the registry's live rejection).
# ---------------------------------------------------------------------------


class _ReadPrincipal:
    role = "operator"
    scopes = frozenset({"operator.read"})
    subject = "tc3-reader"
    display_name = "tc3"


def test_spec_005_tc3_install_requires_admin_scope(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. The classification table pins the admin/read split.
    for method in ("market.install", "market.uninstall", "market.index.build"):
        assert resolve_required_scope(method) == "operator.admin", method
    assert resolve_required_scope("market.outdated") == "operator.read"

    # 2. The same split is what the registry recorded at registration time.
    registry = get_dispatcher()
    for method in ("market.install", "market.uninstall"):
        entry = registry.get_entry(method)
        assert entry is not None and entry.required_scope == "operator.admin", method

    # 3. Authorization itself: read scope is not enough, admin is.
    allowed, missing = authorize_call(
        "market.install", "operator.admin", "operator", frozenset({"operator.read"})
    )
    assert allowed is False and missing == "operator.admin"
    allowed, _missing = authorize_call(
        "market.install", "operator.admin", "operator", frozenset({"operator.admin"})
    )
    assert allowed is True

    # 4. End-to-end through the registry: a read-scoped principal's
    # market.install comes back as an UNAUTHORIZED protocol error — the
    # handler (and therefore any mutation) never runs.
    files = {"SKILL.md": SAFE_SKILL}
    listing = skill_listing(sha256=compute_bundle_tree_sha256(files))
    write_index(tmp_path, [listing])
    service = impl.make_service(tmp_path, monkeypatch, listings=[listing])
    context = RpcContext(conn_id="t21-tc3", principal=_ReadPrincipal())
    # RpcContext is a closed dataclass; the injection seam is a plain
    # attribute the handler reads via getattr(ctx, ..., None).
    context.market_install_service = service
    response = run(
        registry.dispatch("r-tc3", "market.install", {"listingId": "demo.skill"}, context)
    )
    assert response.ok is False
    assert response.error is not None and response.error.code == "UNAUTHORIZED"
    assert not (tmp_path / "skills-lock.json").exists()


# ---------------------------------------------------------------------------
# TC4 — every declared plugin tool carries a P1 sandbox descriptor; a tool
# without one is refused at manifest validation (SPEC-003 §5.1/§5.3).
# ---------------------------------------------------------------------------

_MINI_PLUGIN: dict[str, Any] = {
    "schema_version": 1,
    "id": "demo.weather",
    "name": "Weather",
    "version": "1.0",
    "entry": "demo_weather.impl",
    "tools": [
        {
            "name": "demo_weather_lookup",
            "description": "Fetch weather for a city.",
            "sandbox_domain": "network",
        }
    ],
}


def test_spec_005_tc4_plugin_tool_requires_sandbox_descriptor() -> None:
    from opensquilla.market.plugin_contract import validate_manifest

    manifest, diagnostics = validate_manifest(json.loads(json.dumps(_MINI_PLUGIN)))
    assert not [d for d in diagnostics if d.severity == "error"]
    assert manifest.tools[0].sandbox_domain == "network"

    stripped = json.loads(json.dumps(_MINI_PLUGIN))
    stripped["tools"][0].pop("sandbox_domain")
    _manifest, diagnostics = validate_manifest(stripped)
    assert any(d.code == "PLUGIN_TOOL_SANDBOX_MISSING" for d in diagnostics)


# ---------------------------------------------------------------------------
# TC5 — a tampered source row is visible after a rebuild: the catalog
# stamps per-artifact content digests plus builder/generated_at, so changed
# bytes surface as a changed sha (and, downstream, as TC2's refusal at
# install time against the pinned digest).
# ---------------------------------------------------------------------------


def _corpus_row(prompt_file: str) -> dict[str, str]:
    return {
        "source": "demo-ledger",
        "id": "core-90",
        "expertType": "agent",
        "plugin": "general90",
        "displayName_zh": "演示专家九十",
        "displayName_en": "Demo Expert Ninety",
        "profession_zh": "职业九十",
        "profession_en": "Profession 90",
        "category": "02-Engineering",
        "desc_zh": "演示描述。",
        "desc_en": "a demo row carrying a plain description for the TC5 rebuild",
        "author_zh": "作者九十",
        "author_en": "author-90",
        "visibility": "public",
        "isOPC": "false",
        "createdAt": "2026-02-02T08:00:00Z",
        "updatedAt": "2026-02-02T09:30:00Z",
        "promptFile": prompt_file,
        "avatar": "",
        "tags_zh": "",
        "tags_en": "",
        "quickPrompts_zh": "",
        "defaultInitPrompt_zh": "",
        "memberCount": "",
        "members": "",
        "alias_of": "",
    }


def test_spec_005_tc5_tampered_row_visible_after_rebuild(tmp_path: Path) -> None:
    corpus = tmp_path / "corpus"
    body = corpus / "plugins" / "general90" / "agents"
    body.mkdir(parents=True)
    prompt = body / "core-90.md"
    prompt.write_text("# Demo Expert Ninety\n\nOriginal prompt body.\n", encoding="utf-8")

    fields = list(_corpus_row("x").keys())
    with (corpus / "experts.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerow(_corpus_row("plugins/general90/agents/core-90.md"))

    result_a = read_surface.build_index(
        source_roots=[str(corpus)], out_dir=tmp_path / "idx-a", include_bundled=False
    )
    assert result_a.success is True, result_a.message
    catalog_a = json.loads((tmp_path / "idx-a" / "catalog.json").read_text(encoding="utf-8"))
    listing_a = next(
        item for item in catalog_a["listings_inline"] if item["id"] == "expert.core-90"
    )
    assert listing_a["artifact"]["sha256"] == hashlib.sha256(prompt.read_bytes()).hexdigest()
    # builder + generated_at are stamped: two rebuilds stay distinguishable.
    assert catalog_a["builder"] == read_surface.BUILDER and catalog_a["generated_at"]

    # Tamper the prompt body, rebuild, and the new digest exposes it.
    prompt.write_text("# Demo Expert Ninety\n\nTampered prompt body.\n", encoding="utf-8")
    result_b = read_surface.build_index(
        source_roots=[str(corpus)], out_dir=tmp_path / "idx-b", include_bundled=False
    )
    assert result_b.success is True, result_b.message
    catalog_b = json.loads((tmp_path / "idx-b" / "catalog.json").read_text(encoding="utf-8"))
    listing_b = next(
        item for item in catalog_b["listings_inline"] if item["id"] == "expert.core-90"
    )
    assert listing_b["artifact"]["sha256"] != listing_a["artifact"]["sha256"]
    assert listing_b["artifact"]["sha256"] == hashlib.sha256(prompt.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# TC6 — a broken cite (repo/path that cannot resolve) fails at the SOURCE
# phase with SOURCE_UNAVAILABLE and never reaches the store.
# ---------------------------------------------------------------------------


def test_spec_005_tc6_broken_cite_fails_at_source_phase(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    impl.test_spec_004_broken_cite_link_phase_source(tmp_path, monkeypatch)


# ---------------------------------------------------------------------------
# TC7 — browsing the full corpus answers within the SPEC's 500 ms budget.
# Real evidence: test_spec_006_readsurface.test_browse_full_corpus_under_500ms.
# ---------------------------------------------------------------------------


def test_spec_005_tc7_browse_under_500ms(home: Path) -> None:
    readsurface.test_browse_full_corpus_under_500ms(home)


# ---------------------------------------------------------------------------
# TC8 — an install whose declared tool/command names collide (with builtins
# or with an installed plugin) is rejected with NAME_CONFLICT and writes no
# lockfile entry.
# ---------------------------------------------------------------------------


def test_spec_005_tc8_name_conflict_rejected_no_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    impl.test_spec_004_t8_name_conflict_vs_builtin_rejected_no_entry(tmp_path, monkeypatch)
    impl.test_spec_004_t8_name_conflict_vs_installed_plugin(tmp_path, monkeypatch)
