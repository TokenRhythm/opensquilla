"""Architecture import-contract regression tests."""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "src" / "opensquilla"

APPROVED_PACKAGE_IMPORTS: frozenset[tuple[str, str]] = frozenset({
    # Transport-neutral command intent and exported content are lower-level
    # value contracts; contracts never imports application or archive builders.
    ("application", "contracts"),
    ("artifact_archives.py", "contracts"),
    # Snapshot retention names ToolContext only under TYPE_CHECKING; runtime
    # snapshot imports remain independent of the tools package.
    ("file_snapshot.py", "tools"),
    # Bounded search shares the frontend-neutral canonical display projection
    # and flattened-tool cleanup, keeping match offsets aligned with history.
    ("session", "chat"),
    # Settings owners record opt-in, payload-free timings through a leaf with
    # no OpenSquilla implementation imports; it never changes save semantics.
    ("application", "observability"),
    ("onboarding", "observability"),
    # Source adapters consume the transport-neutral install command's pure
    # identifier parser; application never imports the Skill implementation.
    ("skills", "application"),
    ("agents", "gateway"),
    ("agents", "identity"),
    ("agents", "onboarding"),
    ("agents", "session"),
    # Format-specific delivery validation reuses canonical attachment MIME and
    # container signatures; contracts remains implementation-free.
    ("artifact_validation.py", "contracts"),
    # Retained images reuse canonical MIME limits and content validation before
    # workspace materialization. Contracts never imports the workspace writer.
    ("attachment_workspace.py", "contracts"),
    # Attachment input facades compose domain contracts with active tool policy
    # and executor probes/copies. Dependencies never import these facades back;
    # session lifecycle therefore need not import sandbox implementation.
    ("attachment_fork.py", "sandbox"),
    ("attachment_fork.py", "tools"),
    ("workspace_files.py", "contracts"),
    ("workspace_files.py", "sandbox"),
    ("workspace_files.py", "tools"),
    # ArtifactSession is a durable lower-level domain. It uses the shared
    # async-SQLite compatibility shim, while Gateway, session lifecycle, and
    # context-bound tools consume its public service without an import cycle.
    ("artifact_session", "compat"),
    # Transcript publication and the tool registry share a presentation-only
    # value contract. Contracts remains a leaf and never imports chat or tools.
    ("chat", "contracts"),
    ("channels", "engine"),
    ("channels", "contracts"),
    ("channels", "gateway"),
    ("channels", "session"),
    ("channels", "tools"),
    ("cli", "agents"),
    ("cli", "contracts"),
    ("cli", "dist"),
    ("cli", "engine"),
    ("cli", "eval"),
    ("cli", "gateway"),
    ("cli", "health"),
    # Standalone CLI initializes only its application-managed default workspace;
    # identity bootstrap is a lower-level service and never imports CLI back.
    ("cli", "identity"),
    # The market CLI commands and the gateway composition root import the market
    # implementation package; market never imports the CLI back.
    ("cli", "market"),
    ("cli", "memory"),
    ("cli", "mcp_server"),
    ("cli", "migration"),
    ("cli", "observability"),
    ("cli", "onboarding"),
    ("cli", "persistence"),
    # CLI maintenance commands attach the same typed provider-correlation
    # envelope as the shared turn loop; provider remains a lower-level leaf.
    ("cli", "provider"),
    # The root CLI exposes the offline recovery adapter and writer entrypoints
    # acquire recovery locks; recovery never imports the CLI back.
    ("cli", "recovery"),
    ("cli", "sandbox"),
    ("cli", "search"),
    ("cli", "session"),
    ("cli", "skills"),
    # CLI surfaces emit only closed, consent-gated lifecycle facts through the
    # telemetry package; telemetry never imports the CLI back.
    ("cli", "telemetry"),
    ("cli", "tools"),
    ("cli", "uninstall"),
    # The diagnostics-bundle shim composes gateway redaction, the offline
    # doctor, and onboarding config resolution lazily for the bundle
    # generator; a top-level module (permissions.py precedent) so the
    # low-level observability package never imports upper layers itself.
    ("diagnostics_sources.py", "cli"),
    ("diagnostics_sources.py", "gateway"),
    ("diagnostics_sources.py", "onboarding"),
    ("engine", "agents"),
    # Candidate-loop cancellation uses the canonical Actor value object when
    # rejecting a staged draft during turn cleanup.  The import is lazy and
    # one-way; ArtifactSession does not depend on engine.
    ("engine", "artifact_session"),
    ("engine", "channels"),
    ("engine", "contracts"),
    ("engine", "gateway"),
    ("engine", "identity"),
    ("engine", "memory"),
    ("engine", "observability"),
    ("engine", "persistence"),
    ("engine", "plugins"),
    ("engine", "provider"),
    # Turn-scoped state binding keeps Runtime Pack storage aligned with the
    # configured Gateway state root without making pack health a boot gate.
    ("engine", "runtime_packs"),
    ("engine", "safety"),
    ("engine", "sandbox"),
    ("engine", "session"),
    ("engine", "skills"),
    ("engine", "squilla_router"),
    # Turn and file-parse lifecycle observers terminate in the lower-level
    # scoped telemetry sink and do not expose user content.
    ("engine", "telemetry"),
    ("engine", "tools"),
    # The measurement-only eval harness observes providers (and pricing) through
    # their public surface; nothing imports eval back, so it joins no cycle.
    ("eval", "engine"),
    ("eval", "provider"),
    ("gateway", "agents"),
    ("gateway", "application"),
    ("gateway", "artifact_session"),
    ("gateway", "chat"),
    ("gateway", "channels"),
    ("gateway", "contracts"),
    ("gateway", "engine"),
    ("gateway", "health"),
    ("gateway", "identity"),
    ("gateway", "mcp"),
    ("gateway", "memory"),
    # Gateway PID compatibility delegates to the shared recovery lock protocol.
    ("gateway", "recovery"),
    ("gateway", "observability"),
    ("gateway", "onboarding"),
    ("gateway", "persistence"),
    ("gateway", "provider"),
    # Runtime Pack management and status are exposed through best-effort RPCs;
    # catalog or package failures are contained by the runtime service.
    ("gateway", "runtime_packs"),
    ("gateway", "sandbox"),
    # Browser-facing approval projections reuse the canonical secret redactor;
    # safety is a lower-level leaf and does not import gateway back.
    ("gateway", "safety"),
    ("gateway", "scheduler"),
    ("gateway", "search"),
    ("gateway", "session"),
    ("gateway", "skills"),
    # Gateway composition owns scoped telemetry lifecycle and its authenticated
    # consent RPC boundary; telemetry does not import Gateway implementation.
    ("gateway", "telemetry"),
    ("gateway", "tools"),
    # The reusable Python Gateway client shares the bounded WebSocket receive
    # contract with the CLI client; contracts remains implementation-free.
    ("gateway_client.py", "contracts"),
    # The top-level Git resolver consults the optional managed Git Bash
    # pack and its active runtime policy lazily on Windows; neither dependency
    # imports the resolver back.
    ("git_runtime.py", "runtime_packs"),
    ("git_runtime.py", "sandbox"),
    ("identity", "safety"),
    ("identity", "session"),
    # MCP image results share the canonical attachment limits and byte validator.
    # Contracts is a leaf; tool visibility and sandbox policy remain in tools.
    ("mcp", "contracts"),
    # MCP redacts long tool errors before storing them for later retrieval.
    ("mcp", "safety"),
    ("mcp", "tools"),
    ("memory", "agents"),
    ("memory", "compat"),
    ("memory", "engine"),
    # The project-workspace aggregate owns validation across agent identity,
    # sandbox run contexts, and persisted session bindings. It remains a
    # top-level composition module rather than a dependency of those packages.
    ("project_workspaces.py", "agents"),
    ("project_workspaces.py", "sandbox"),
    ("project_workspaces.py", "session"),
    # Provider, session, and tools share the import-cycle-safe turn execution
    # contract. Contracts remains a lower-level leaf and imports none of them.
    ("provider", "contracts"),
    ("session", "contracts"),
    ("tools", "contracts"),
    ("memory", "gateway"),
    ("memory", "identity"),
    ("memory", "provider"),
    ("memory", "safety"),
    ("memory", "session"),
    # Market persona activation registers agents and reads onboarding config
    # lazily; neither package imports market back.
    ("market", "agents"),
    # The market RPC implementation body types its context against the gateway
    # RPC surface and reuses the atomic config writer lazily. The gateway package
    # itself no longer imports market: registration stays in the gateway RPC
    # loader and delegates through gateway/market_seam.py, so this edge is
    # one-way and market joins no import cycle.
    ("market", "gateway"),
    ("market", "onboarding"),
    # Plugin loading and install/uninstall reuse the sandbox descriptor, the
    # skills hub transaction/lockfile/scanner and the tool registry contracts.
    ("market", "sandbox"),
    ("market", "skills"),
    ("market", "tools"),
    ("memory", "tools"),
    ("migration", "gateway"),
    # Full-profile import publishes through the shared no-replace recovery
    # transaction layer; recovery does not import migration back.
    ("migration", "recovery"),
    ("migration", "onboarding"),
    # Setup mutations reuse the settings owner's secret-provenance rules.
    # Application has no dependency back on onboarding or runtime packages.
    ("onboarding", "application"),
    ("onboarding", "channels"),
    ("onboarding", "gateway"),
    ("onboarding", "provider"),
    ("onboarding", "search"),
    # Runtime writers acquire the hardened profile-operation lock through a
    # narrow top-level facade. Recovery owns the platform-specific mechanics;
    # lower-level packages must not import the recovery package directly.
    ("profile_operation_lock.py", "recovery"),
    # Profile import uses a narrow top-level facade for no-replace publication,
    # metadata preservation, native path handling, and the shared profile lock.
    ("profile_import_io.py", "recovery"),
    # The same facade reuses migration's handle-pinned Windows source reader;
    # the lower-level memory package remains independent of migration internals.
    ("profile_import_io.py", "migration"),
    ("permissions.py", "sandbox"),
    # Prompt-annotation rendering is a package-neutral transcript/runtime
    # protocol facade. It uses only the low-level injection guard so chat and
    # engine do not import Gateway or the durable ArtifactSession package.
    ("prompt_annotations.py", "safety"),
    # turn_error_writer scrubs free-text error records through the low-level
    # observability.redact utility before insert — sound downward layering.
    ("persistence", "observability"),
    ("persistence", "skills"),
    ("provider", "engine"),
    # Official TokenRhythm transports reuse the passive install identity and
    # its shared privacy policy; observability remains a leaf and never imports
    # provider back.
    ("provider", "observability"),
    ("provider", "safety"),
    # Provider argument repair reuses the tool alias/schema helpers (lazy import).
    ("provider", "tools"),
    ("result_budget.py", "search"),
    # Trusted web-tool failure parsing reuses the canonical search query
    # normalizer; the helper stays top-level so execution_status remains
    # independent of package import side effects.
    ("search_tool_outcome.py", "search"),
    ("router_control.py", "engine"),
    ("sandbox", "application"),
    ("sandbox", "gateway"),
    # Direct-update migration reuses the profile lock implementation owned by
    # recovery. Recovery no longer imports sandbox back, so this stays one-way.
    ("sandbox", "recovery"),
    # The launcher consults Runtime Packs before the legacy bundled-runtime
    # compatibility layout.  The lookup is lazy and fail-open for app startup.
    ("sandbox", "runtime_packs"),
    ("sandbox", "safety"),
    ("sandbox", "tools"),
    ("scheduler", "agents"),
    ("scheduler", "channels"),
    ("scheduler", "compat"),
    ("scheduler", "engine"),
    ("scheduler", "gateway"),
    # Persisted cron jobs decode legacy run-mode names through the sandbox
    # compatibility codec; the package-neutral vocabulary avoids wider edges.
    ("scheduler", "sandbox"),
    ("scheduler", "session"),
    ("scheduler", "skills"),
    ("scheduler", "tools"),
    ("session", "artifact_session"),
    ("session", "compat"),
    ("session", "engine"),
    ("session", "gateway"),
    ("session", "memory"),
    ("session", "persistence"),
    ("session", "provider"),
    # Side conversation snapshots reuse the sandbox owner's validated grant
    # projection, so parent once/temporary authorization is never duplicated.
    ("session", "sandbox"),
    ("session", "tools"),
    ("skills", "engine"),
    ("skills", "gateway"),
    ("skills", "memory"),
    ("skills", "observability"),
    ("skills", "persistence"),
    ("skills", "provider"),
    ("skills", "safety"),
    ("skills", "tools"),
    # Telemetry uses the shared async-SQLite shim and passive-network privacy
    # policy; both remain lower-level dependencies and introduce no cycle.
    ("telemetry", "compat"),
    ("telemetry", "observability"),
    ("tools", "agents"),
    ("tools", "artifact_session"),
    ("tools", "channels"),
    ("tools", "engine"),
    ("tools", "gateway"),
    ("tools", "identity"),
    ("tools", "memory"),
    ("tools", "provider"),
    # Shell execution reads only verified active Runtime Pack roots and keeps
    # host fallback ordering in the shared resolver.
    ("tools", "runtime_packs"),
    ("tools", "safety"),
    ("tools", "sandbox"),
    ("tools", "scheduler"),
    ("tools", "search"),
    ("tools", "session"),
    ("tools", "skills"),
    ("uninstall", "gateway"),
})

APPROVED_CYCLIC_PACKAGES: frozenset[str] = frozenset({
    "agents",
    "channels",
    "engine",
    "gateway",
    "identity",
    "mcp",
    "memory",
    "onboarding",
    "persistence",
    "provider",
    "sandbox",
    "scheduler",
    "session",
    "skills",
    "tools",
})


def _top_level_packages() -> set[str]:
    return {
        path.name
        for path in PACKAGE_ROOT.iterdir()
        if path.is_dir() and not path.name.startswith("__")
    }


def _resolve_relative_import(file_path: Path, node: ast.ImportFrom) -> list[str]:
    rel_path = file_path.relative_to(PACKAGE_ROOT)
    package_parts = ("opensquilla", *rel_path.parent.parts)
    if node.level > len(package_parts):
        return []

    base_parts = package_parts[: len(package_parts) - node.level + 1]
    module_parts = tuple(node.module.split(".")) if node.module else ()
    resolved = ".".join((*base_parts, *module_parts))
    if resolved == "opensquilla":
        return [f"opensquilla.{alias.name}" for alias in node.names if alias.name != "*"]
    return [resolved]


def _module_imports(tree: ast.AST, file_path: Path) -> list[str]:
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                modules.extend(_resolve_relative_import(file_path, node))
            elif node.module:
                modules.append(node.module)
    return modules


def _package_import_edges() -> set[tuple[str, str]]:
    packages = _top_level_packages()
    edges: set[tuple[str, str]] = set()
    for file_path in PACKAGE_ROOT.rglob("*.py"):
        if "__pycache__" in file_path.parts:
            continue
        source_pkg = file_path.relative_to(PACKAGE_ROOT).parts[0]
        tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
        for module in _module_imports(tree, file_path):
            if not module.startswith("opensquilla."):
                continue
            parts = module.split(".")
            if len(parts) < 2:
                continue
            target_pkg = parts[1]
            if target_pkg in packages and target_pkg != source_pkg:
                edges.add((source_pkg, target_pkg))
    return edges


def _strongly_connected_components(
    edges: set[tuple[str, str]], packages: set[str]
) -> list[frozenset[str]]:
    adjacency: dict[str, set[str]] = {package: set() for package in packages}
    for source, target in edges:
        adjacency.setdefault(source, set()).add(target)
        adjacency.setdefault(target, set())

    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indexes: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    components: list[frozenset[str]] = []

    def visit(package: str) -> None:
        nonlocal index
        indexes[package] = index
        lowlinks[package] = index
        index += 1
        stack.append(package)
        on_stack.add(package)

        for target in adjacency.get(package, set()):
            if target not in indexes:
                visit(target)
                lowlinks[package] = min(lowlinks[package], lowlinks[target])
            elif target in on_stack:
                lowlinks[package] = min(lowlinks[package], indexes[target])

        if lowlinks[package] == indexes[package]:
            component: set[str] = set()
            while True:
                target = stack.pop()
                on_stack.remove(target)
                component.add(target)
                if target == package:
                    break
            components.append(frozenset(component))

    for package in sorted(adjacency):
        if package not in indexes:
            visit(package)
    return components


def test_package_imports_do_not_add_new_edges() -> None:
    """New top-level package imports must update the architecture contract deliberately."""
    actual_edges = _package_import_edges()
    unexpected = actual_edges - APPROVED_PACKAGE_IMPORTS
    assert not unexpected, "Unexpected package import edges: " + ", ".join(
        f"{source}->{target}" for source, target in sorted(unexpected)
    )


def test_relative_imports_are_resolved_for_edge_detection() -> None:
    tree = ast.parse("from ..gateway.routing import build_channel_route_envelope\n")
    fake_file = PACKAGE_ROOT / "scheduler" / "handlers.py"

    assert "opensquilla.gateway.routing" in _module_imports(tree, fake_file)


def test_new_packages_do_not_join_existing_circular_dependency_baseline() -> None:
    """The known cyclic package set is a shrink target, not an expansion point."""
    actual_edges = _package_import_edges()
    cyclic_packages = frozenset(
        package
        for component in _strongly_connected_components(actual_edges, _top_level_packages())
        if len(component) > 1
        for package in component
    )
    unexpected = cyclic_packages - APPROVED_CYCLIC_PACKAGES
    assert not unexpected, "Packages unexpectedly joined import cycles: " + ", ".join(
        sorted(unexpected)
    )


def test_contracts_package_stays_implementation_free() -> None:
    actual_edges = _package_import_edges()
    implementation_edges = {
        target for source, target in actual_edges if source == "contracts"
    }

    assert not implementation_edges, (
        "contracts must not import implementation packages: "
        + ", ".join(sorted(implementation_edges))
    )


def test_settings_save_timing_stays_an_implementation_independent_leaf() -> None:
    path = PACKAGE_ROOT / "observability" / "settings_save.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assert not [
        name for name in _module_imports(tree, path) if name.startswith("opensquilla.")
    ]


def test_recovery_read_budget_stays_independent_of_implementation_packages() -> None:
    path = PACKAGE_ROOT / "recovery_read_budget.py"
    tree = ast.parse(path.read_text(encoding="utf-8"))
    assert [name for name in _module_imports(tree, path) if name.startswith("opensquilla.")] == [
        "opensquilla.session_key",
    ]
