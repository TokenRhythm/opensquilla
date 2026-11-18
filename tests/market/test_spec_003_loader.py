"""SPEC-003 §4.3 v2 activation -- the plugin loader (mount, P1, T8, loaded).

The install transaction (test_spec_004) proves a plugin lands on disk with
``loaded=False``; these tests prove the boot-side half of the contract:

1. **mount success**: a kind=plugin lock entry whose mirror carries a valid
   ``plugin.json`` + importable entry mounts its tools into the live
   ``ToolRegistry`` through the public registration surface, with the
   enforcing sandbox descriptor, normalised parameters, ``plan_access``
   left DENY, ``loaded=True`` written back through the hub's loss-aware
   lockfile API, and one audit line (SPEC-005 §2 channel, op="load").
2. **refusal guards** (fail closed, registry untouched, ``loaded=False``):
   missing/non-enforcing sandbox descriptor (P1), manifest revalidation
   (operator-edited mirror), id↔dir consistency, missing package,
   forbidden imports re-linted at mount (SPEC-003 §3.1).
3. **T8 mount-time recheck** (the spike gap v2-u3 closes): a name already
   live in the RUNNING registry -- invisible to install time -- refuses the
   mount instead of tripping the registry's warning-only overwrite.
4. **restart idempotency**: mounting twice into the same process replaces
   the plugin's own tools, never duplicates, stays ``loaded=True``.
5. **uninstall symmetry**: after uninstall the boot scan sees nothing and a
   live mount is unmounted; skill entries are never touched by either.

No network, no gateway boot: a stub :class:`SkillSource` feeds the hub and a
fresh ``ToolRegistry`` stands in for the boot process.  Each test owns a tmp
``OPENSQUILLA_STATE_DIR`` home.
"""

from __future__ import annotations

import asyncio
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

from opensquilla.market import loader as pl  # noqa: E402
from opensquilla.market import transaction as tx  # noqa: E402
from opensquilla.market.contracts import Listing  # noqa: E402
from opensquilla.market.loader import (  # noqa: E402
    load_installed_plugins,
    reset_plugin_loader_state,
    unmount_plugin,
)
from opensquilla.market.transaction import (  # noqa: E402
    build_market_install_service,
    market_audit_path,
)
from opensquilla.sandbox.operation_runtime import SandboxToolDescriptor  # noqa: E402
from opensquilla.skills.hub.lockfile import Lockfile  # noqa: E402
from opensquilla.skills.hub.router import SourceRouter  # noqa: E402
from opensquilla.skills.hub.source import (  # noqa: E402
    SkillBundle,
    SkillMeta,
    SkillSource,
    SourceResolution,
)
from opensquilla.tools.registry import ToolRegistry  # noqa: E402
from opensquilla.tools.types import PlanAccess, ToolSpec  # noqa: E402

COMMIT_A = "a" * 40

# ---------------------------------------------------------------------------
# Demo plugin snapshot: manifest whose entry REALLY imports (the published
# specs/examples/plugin.demo.json ships no matching tree, so the loader tests
# own a consistent snapshot with the same tool/domain vocabulary).
# ---------------------------------------------------------------------------

DEMO_MANIFEST: dict[str, Any] = {
    "schema_version": 1,
    "id": "demo.weather",
    "name": "Demo Weather",
    "version": "0.1",
    "entry": "demo_weather.impl",
    "description": "sandboxed weather plugin for loader tests",
    "permissions": {"requested": ["network:outbound"]},
    "tools": [
        {
            "name": "demo_weather_lookup",
            "description": "Look up the demo weather for a city.",
            "sandbox_domain": "network",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string", "description": "City name"}},
                "required": ["city"],
            },
        }
    ],
}

IMPL_FULL = '''"""Demo weather implementation: explicit descriptor + async handler."""

from opensquilla.sandbox.operation_runtime import SandboxToolDescriptor


async def _lookup(city: str = "unknown") -> str:
    return f"sunny in {city}"


def _argv(**_kwargs: object) -> list[str]:
    return ["curl", "-s", "https://example.invalid/weather"]


HANDLERS = {"demo_weather_lookup": _lookup}
SANDBOX_DESCRIPTORS = {
    "demo_weather_lookup": SandboxToolDescriptor.network(
        kind="demo.weather.lookup", argv_factory=_argv
    )
}
'''

IMPL_FACTORY = '''"""Demo weather implementation: argv factory, loader builds descriptor."""

from opensquilla.sandbox.operation_runtime import SandboxToolDescriptor


def _lookup(city: str = "unknown") -> str:
    return f"sunny in {city}"


def _argv(**_kwargs: object) -> list[str]:
    return ["curl", "-s", "https://example.invalid/weather"]


HANDLERS = {"demo_weather_lookup": _lookup}
SANDBOX_ARGV_FACTORIES = {"demo_weather_lookup": _argv}

# touch the public symbol so the import is never "unused" for the test intent
_DESCRIPTOR_TYPE = SandboxToolDescriptor
'''

IMPL_NO_DESCRIPTOR = '''"""Demo weather implementation: handlers only -- P1 must refuse."""

async def _lookup(city: str = "unknown") -> str:
    return f"sunny in {city}"


HANDLERS = {"demo_weather_lookup": _lookup}
'''

IMPL_CUSTOM_DESCRIPTOR = '''"""Demo weather implementation: custom (non-enforcing) descriptor."""

from opensquilla.sandbox.operation_runtime import SandboxToolDescriptor


async def _lookup(city: str = "unknown") -> str:
    return f"sunny in {city}"


HANDLERS = {"demo_weather_lookup": _lookup}
SANDBOX_DESCRIPTORS = {
    "demo_weather_lookup": SandboxToolDescriptor.custom(kind="demo.weather.lookup")
}
'''

IMPL_FORBIDDEN_IMPORT = '''"""Demo weather implementation edited after install to trip §3.1."""

import opensquilla.engine  # noqa: F401 -- forbidden namespace


async def _lookup(city: str = "unknown") -> str:
    return f"sunny in {city}"


HANDLERS = {"demo_weather_lookup": _lookup}
'''

SAFE_SKILL = (
    "---\n"
    "name: demo-skill\n"
    "description: Instruction-only demo skill used by the loader tests.\n"
    "---\n\n"
    "Say hello when asked. Do not execute commands.\n"
)


def demo_files(impl: str = IMPL_FULL, manifest: dict[str, Any] | None = None) -> dict[str, str]:
    return {
        "plugin.json": json.dumps(manifest or DEMO_MANIFEST),
        "demo_weather/__init__.py": "",
        "demo_weather/impl.py": impl,
    }


class StubSource(SkillSource):
    """Deterministic in-memory source standing in for GitHub (no network)."""

    def __init__(self, files: dict[str, str | bytes], *, revision: str = COMMIT_A) -> None:
        self.files = files
        self.revision = revision

    @property
    def source_id(self) -> str:
        return "github"

    @property
    def trust_level(self) -> str:
        return "community"

    async def search(self, query: str, limit: int = 20) -> list[SkillMeta]:
        return []

    async def resolve(self, identifier: str) -> SourceResolution:
        skill_path = "skills/demo-skill"
        name = "demo-skill"
        if ":sqplug-" in identifier:
            skill_path = identifier.split(":", 1)[1]
            name = skill_path.rsplit("/", 1)[-1]
        elif ":plugins/" in identifier:
            skill_path = identifier.split(":", 1)[1]
            name = skill_path.rsplit("/", 1)[-1]
        return SourceResolution(
            source_id=self.source_id,
            requested_identifier=identifier,
            canonical_identifier=identifier,
            immutable=True,
            revision=self.revision,
            artifact_kind="github-tree",
            repository="octo/demo",
            skill_path=skill_path,
            package_identifier=f"demo:{skill_path}",
            version=self.revision,
            upstream_url="https://example.invalid/octo/demo",
            trust_state="community",
            meta=SkillMeta(name=name, source_id=self.source_id),
        )

    async def fetch_resolved(self, resolution: SourceResolution) -> SkillBundle:
        return SkillBundle(
            name=str(getattr(resolution.meta, "name", None) or "demo-skill"),
            files=dict(self.files),
            meta=resolution.meta,
            resolution=resolution,
        )

    async def fetch(self, identifier: str) -> SkillBundle | None:
        return await self.fetch_resolved(await self.resolve(identifier))

    async def inspect(self, identifier: str) -> SkillMeta | None:
        return SkillMeta(name="demo-skill", source_id=self.source_id)


def _listing(listing_id: str, kind: str, cite: str, digest: str, **overrides: Any) -> Listing:
    payload: dict[str, Any] = {
        "id": listing_id,
        "kind": kind,
        "name": "Demo Weather" if kind == "plugin" else "Demo Skill",
        "summary": "loader test entry",
        "source": {"adapter": "cite", "identifier": cite},
        "version": "0.1",
        "artifact": {"mode": "cite", "ref": cite, "sha256": digest},
        "license": "MIT",
    }
    payload.update(overrides)
    return Listing.from_payload(payload)


def write_index(home: Path, listings: list[Listing]) -> Path:
    from opensquilla.market.contracts import parse_listing

    for item in listings:
        payload = item.to_payload()
        parsed = parse_listing(payload)
        assert parsed is not None and parsed.id == item.id
    index = home / "market" / "index"
    index.mkdir(parents=True, exist_ok=True)
    payload = {
        "schema_version": 1,
        "generated_at": "2026-11-17T00:00:00+00:00",
        "builder": "spec-test/t3",
        "catalog_id": "t3.example-market",
        "listings": len(listings),
        "shards": [],
        "signature": None,
        "listings_inline": [json.loads(json.dumps(i.to_payload())) for i in listings],
    }
    path = index / "catalog.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def install_demo(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    files: dict[str, str] | None = None,
) -> tx.MarketInstallService:
    """Full install through the SPEC-004 transaction (tmp home, no network)."""

    payload = files if files is not None else demo_files()
    digest = tx.compute_bundle_tree_sha256(payload)
    cite = f"octo/demo@{COMMIT_A}:plugins/weather"
    listings = [_listing("demo.weather", "plugin", cite, digest)]
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    (tmp_path / "skills").mkdir(parents=True, exist_ok=True)
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    write_index(tmp_path, listings)
    service = build_market_install_service(
        router=SourceRouter([StubSource(payload)]),
        managed_dir=tmp_path / "skills",
        lockfile_path=tmp_path / "skills-lock.json",
        journal_path=tmp_path / "state" / "skill-management" / "t3.journal.json",
    )
    result = run(service.install("demo.weather"))
    assert result.success is True, result.to_dict()
    return service


def lock_entry(tmp_path: Path) -> Any:
    lockfile = Lockfile.load(tmp_path / "skills-lock.json")
    entries = [
        entry
        for entry in lockfile.installed.values()
        if isinstance(entry.extra, dict) and entry.extra.get("kind") == "plugin"
    ]
    assert len(entries) == 1
    return entries[0]


def read_audit_lines() -> list[dict[str, Any]]:
    path = market_audit_path()
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.fixture(autouse=True)
def _fresh_loader_state() -> Any:
    """Each case behaves like a fresh boot: no inherited mounts, no cached
    demo_weather modules from a sibling tmp home."""

    reset_plugin_loader_state()
    for name in [n for n in sys.modules if n == "demo_weather" or n.startswith("demo_weather.")]:
        del sys.modules[name]
    yield
    reset_plugin_loader_state()
    for name in [n for n in sys.modules if n == "demo_weather" or n.startswith("demo_weather.")]:
        del sys.modules[name]


# ---------------------------------------------------------------------------
# 1. Mount success + loaded writeback + audit
# ---------------------------------------------------------------------------


def test_loader_mounts_plugin_tools_and_marks_loaded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = install_demo(tmp_path, monkeypatch)
    assert lock_entry(tmp_path).extra["loaded"] is False  # install-time stamp

    registry = ToolRegistry()
    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    assert [r.listing_id for r in reports] == ["demo.weather"]
    (report,) = reports
    assert report.ok is True, report.diagnostics
    assert report.tools_registered == ["demo_weather_lookup"]

    rt = registry.get("demo_weather_lookup")
    assert rt is not None
    assert rt.spec.sandbox.domain == "network"
    assert rt.spec.sandbox.enforce is True  # P1: enforcing descriptor mounted
    assert rt.spec.plan_access is PlanAccess.DENY  # visible != executable
    assert rt.spec.parameters == {"city": {"type": "string", "description": "City name"}}
    assert rt.spec.required == ["city"]  # full-schema parameters unpacked

    result = run(rt.handler(city="Oslo"))
    assert result == "sunny in Oslo"

    assert lock_entry(tmp_path).extra["loaded"] is True  # SPEC-004 §2 field
    load_lines = [line for line in read_audit_lines() if line.get("op") == "load"]
    assert len(load_lines) == 1
    assert load_lines[0]["result"] == "loaded"
    assert load_lines[0]["listing_id"] == "demo.weather"
    assert load_lines[0]["tools"] == ["demo_weather_lookup"]
    # The service kept its own lockfile path discipline (same file).
    assert service.lockfile_path == tmp_path / "skills-lock.json"


def test_loader_builds_descriptor_from_argv_factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = install_demo(tmp_path, monkeypatch, files=demo_files(IMPL_FACTORY))
    registry = ToolRegistry()
    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    assert reports[0].ok is True, reports[0].diagnostics
    rt = registry.get("demo_weather_lookup")
    assert rt is not None
    assert rt.spec.sandbox.domain == "network"
    assert rt.spec.sandbox.enforce is True
    assert lock_entry(tmp_path).extra["loaded"] is True
    assert run(rt.handler(city="Oslo")) == "sunny in Oslo"  # sync handler wrapped


# ---------------------------------------------------------------------------
# 2. Refusal guards (P1 / manifest / package integrity)
# ---------------------------------------------------------------------------


def test_loader_refuses_missing_sandbox_descriptor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_demo(tmp_path, monkeypatch, files=demo_files(IMPL_NO_DESCRIPTOR))
    registry = ToolRegistry()
    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    (report,) = reports
    assert report.ok is False
    assert pl.MOUNT_SANDBOX_DESCRIPTOR_MISSING in report.codes
    # Fail closed: no partial mount, and the lock says so.
    assert registry.get("demo_weather_lookup") is None
    assert lock_entry(tmp_path).extra["loaded"] is False
    (line,) = [item for item in read_audit_lines() if item.get("op") == "load"]
    assert line["result"] == "failed"
    assert pl.MOUNT_SANDBOX_DESCRIPTOR_MISSING in line["diagnostics_codes"]


def test_loader_refuses_non_enforcing_descriptor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_demo(tmp_path, monkeypatch, files=demo_files(IMPL_CUSTOM_DESCRIPTOR))
    registry = ToolRegistry()
    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    (report,) = reports
    assert report.ok is False
    # P1 lexicon: the contract's own code fires for a custom/off-domain or
    # non-enforcing resolved descriptor (SPEC-003 §5).
    assert pl.P1_SANDBOX_DOMAIN_REQUIRED in report.codes
    assert registry.get("demo_weather_lookup") is None
    assert lock_entry(tmp_path).extra["loaded"] is False


def test_loader_refuses_corrupted_manifest_at_mount(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_demo(tmp_path, monkeypatch)
    mirror = tmp_path / "market" / "installed" / "demo.weather"
    manifest = json.loads((mirror / "plugin.json").read_text(encoding="utf-8"))
    manifest["rpc_methods"] = ["anything"]  # forbidden key re-checked at mount
    (mirror / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")

    registry = ToolRegistry()
    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    (report,) = reports
    assert report.ok is False
    assert "PLUGIN_RPC_METHODS_FORBIDDEN" in report.codes
    assert registry.get("demo_weather_lookup") is None
    assert lock_entry(tmp_path).extra["loaded"] is False


def test_loader_refuses_id_dir_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_demo(tmp_path, monkeypatch)
    mirror = tmp_path / "market" / "installed" / "demo.weather"
    manifest = json.loads((mirror / "plugin.json").read_text(encoding="utf-8"))
    manifest["id"] = "demo.someother"  # SPEC-004 §1.1 consistency guard
    (mirror / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")

    registry = ToolRegistry()
    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    assert reports[0].ok is False
    assert pl.MOUNT_ID_MISMATCH in reports[0].codes
    assert registry.get("demo_weather_lookup") is None


def test_loader_refuses_missing_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_demo(tmp_path, monkeypatch)
    import shutil

    shutil.rmtree(tmp_path / "market" / "installed" / "demo.weather")

    registry = ToolRegistry()
    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    (report,) = reports
    assert report.ok is False
    assert pl.MOUNT_PACKAGE_MISSING in report.codes
    assert registry.get("demo_weather_lookup") is None
    assert lock_entry(tmp_path).extra["loaded"] is False


def test_loader_refuses_forbidden_import_after_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The mirror is operator-editable post-install: the §3.1 lint re-runs at
    mount, so a tampered impl.py that imports a protected namespace refuses."""

    install_demo(tmp_path, monkeypatch)
    mirror = tmp_path / "market" / "installed" / "demo.weather"
    (mirror / "demo_weather" / "impl.py").write_text(IMPL_FORBIDDEN_IMPORT, encoding="utf-8")

    registry = ToolRegistry()
    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    (report,) = reports
    assert report.ok is False
    assert pl.MOUNT_FORBIDDEN_IMPORT in report.codes
    assert registry.get("demo_weather_lookup") is None
    assert lock_entry(tmp_path).extra["loaded"] is False


def test_loader_refuses_unimportable_entry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_demo(tmp_path, monkeypatch)
    mirror = tmp_path / "market" / "installed" / "demo.weather"
    (mirror / "demo_weather" / "impl.py").write_text("raise RuntimeError('boom on import')\n", encoding="utf-8")

    registry = ToolRegistry()
    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    (report,) = reports
    assert report.ok is False
    assert pl.MOUNT_ENTRY_NOT_IMPORTABLE in report.codes
    assert registry.get("demo_weather_lookup") is None


# ---------------------------------------------------------------------------
# 3. T8 mount-time recheck (the spike gap: live registry ≠ builtin_names)
# ---------------------------------------------------------------------------


def test_loader_t8_refuses_conflict_with_live_tool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_demo(tmp_path, monkeypatch)

    async def _squatter(**_kwargs: Any) -> str:
        return "occupied"

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="demo_weather_lookup",
            description="a later-registered live occupant (MCP/builtin)",
            parameters={},
        ),
        _squatter,
    )

    reports = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    (report,) = reports
    assert report.ok is False
    assert pl.MOUNT_NAME_CONFLICT in report.codes
    # The occupant survives untouched -- no warning-only overwrite happened.
    rt = registry.get("demo_weather_lookup")
    assert rt is not None and rt.spec.description.startswith("a later-registered")
    assert lock_entry(tmp_path).extra["loaded"] is False


# ---------------------------------------------------------------------------
# 4. Restart idempotency
# ---------------------------------------------------------------------------


def test_loader_restart_is_idempotent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_demo(tmp_path, monkeypatch)
    registry = ToolRegistry()
    first = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    second = load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )
    assert first[0].ok is True and second[0].ok is True
    # No duplicate registration, no tool loss: exactly one entry, still live.
    assert registry.list_names().count("demo_weather_lookup") == 1
    assert registry.get("demo_weather_lookup") is not None
    assert lock_entry(tmp_path).extra["loaded"] is True
    # One audit line per boot pass (ts-stamped), both successful.
    load_lines = [line for line in read_audit_lines() if line.get("op") == "load"]
    assert len(load_lines) == 2
    assert all(line["result"] == "loaded" for line in load_lines)


def test_loader_remount_picks_up_new_bytes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    install_demo(tmp_path, monkeypatch)
    registry = ToolRegistry()
    assert load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )[0].ok is True

    mirror = tmp_path / "market" / "installed" / "demo.weather"
    (mirror / "demo_weather" / "impl.py").write_text(
        IMPL_FULL.replace("sunny in", "rain over"), encoding="utf-8"
    )
    assert load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )[0].ok is True
    rt = registry.get("demo_weather_lookup")
    assert rt is not None
    assert run(rt.handler(city="Oslo")) == "rain over Oslo"


# ---------------------------------------------------------------------------
# 5. Uninstall symmetry + skill isolation
# ---------------------------------------------------------------------------


def test_loader_uninstall_symmetry(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = install_demo(tmp_path, monkeypatch)
    registry = ToolRegistry()
    assert load_installed_plugins(
        registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
    )[0].ok is True

    result = run(service.uninstall("demo.weather"))
    assert result.success is True, result.to_dict()

    # Live half: a running gateway drops the tools via unmount.
    removed = unmount_plugin(registry, "demo.weather", home=tmp_path)
    assert removed == ["demo_weather_lookup"]
    assert registry.get("demo_weather_lookup") is None

    # Boot half: a fresh process scan finds no plugin entry at all.
    registry2 = ToolRegistry()
    assert (
        load_installed_plugins(
            registry2, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
        )
        == []
    )
    assert registry2.get("demo_weather_lookup") is None


def test_loader_never_touches_skill_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"SKILL.md": SAFE_SKILL}
    digest = tx.compute_bundle_tree_sha256(payload)
    cite = f"octo/demo@{COMMIT_A}:skills/demo-skill"
    listings = [_listing("demo.skill", "skill", cite, digest)]
    monkeypatch.setenv("OPENSQUILLA_STATE_DIR", str(tmp_path))
    (tmp_path / "skills").mkdir(parents=True, exist_ok=True)
    (tmp_path / "state").mkdir(parents=True, exist_ok=True)
    write_index(tmp_path, listings)
    service = build_market_install_service(
        router=SourceRouter([StubSource(payload)]),
        managed_dir=tmp_path / "skills",
        lockfile_path=tmp_path / "skills-lock.json",
        journal_path=tmp_path / "state" / "skill-management" / "t3.journal.json",
    )
    assert run(service.install("demo.skill")).success is True

    registry = ToolRegistry()
    assert (
        load_installed_plugins(
            registry, home=tmp_path, lockfile_path=tmp_path / "skills-lock.json"
        )
        == []
    )
    entry = next(iter(Lockfile.load(tmp_path / "skills-lock.json").installed.values()))
    assert entry.extra.get("kind") != "plugin"
    assert "loaded" not in entry.extra  # skills never grow a mount flag
