"""SPEC-003 §4.3 v2 activation: the market plugin loader.

The v1 contract froze this module to *interfaces only* (SPEC-003 §7.2:
"装载期 import 白名单是 v2 议题……运行期装载器 v2 设计，SPEC-004 的
``loaded`` 字段届时激活").  This is that v2 loader: at boot it scans the
lockfile for market plugin entries, re-validates each installed
``plugin.json`` against the contract, mounts the plugin's ``tools[]`` into
the live :class:`~opensquilla.tools.registry.ToolRegistry` through the
spike-validated public registration chain (SPEC-003 §2 / spike S1), and
writes ``loaded`` back through the SPEC-004 §2 market-side lockfile fields.

Red lines honoured here (SPEC-003 §5 P4 / ADR 0007 / SPEC-004 §1.1):

* no ``engine/`` and no ``skills/hub/`` internals are touched -- the only
  engine-adjacent objects used are the public registration surface
  (``ToolRegistry.register/unregister/get``), ``ToolSpec`` and the
  ``SandboxToolDescriptor`` factories, exactly as spike S1 validated;
* the lockfile mutation goes through the hub's own loss-aware
  ``Lockfile.load``/``save`` and only ever writes the market-side
  ``extra`` annotations SPEC-004 §2 defines (``loaded``);
* failures never abort boot: a refused plugin leaves the registry
  untouched, marks ``loaded=False``, and appends one audit line
  (SPEC-005 §2 channel, shared with install/uninstall -- no second one).

Mount-time guarantees beyond install time:

* **P1 re-enforcement** (SPEC-003 §5): every declared tool must resolve to
  a real ``SandboxToolDescriptor`` whose domain equals the manifest
  ``sandbox_domain``, sits in ``PLUGIN_TOOL_SANDBOX_DOMAINS`` and carries
  ``enforce=True``.  A missing or non-enforcing descriptor refuses the
  whole plugin (fail closed -- a half-mounted plugin would make
  ``loaded=True`` a lie).
* **T8 mount-time recheck** (SPEC-005 §2, spike gap): install-time conflict
  checks cannot see what the *running process* registers afterwards (MCP
  bridges, late builtins).  Before mounting, every tool name is rechecked
  against the live registry; a foreign occupant refuses the plugin.
* **install-lint recheck**: the forbidden-import lint (SPEC-003 §3.1) is
  re-run over the package bytes at mount time, because the mirror on disk
  is operator-editable after install.

Implementation-module contract (this file defines it; SPEC-003 deliberately
left the handler-binding convention to the loader):

``plugin.json`` ``entry`` is a dotted module path inside the installed
package (SPEC-003 §3.2).  The imported module must expose:

* ``HANDLERS: Mapping[str, Callable[..., str | Awaitable[str]]]`` -- one
  callable per declared tool name (keyword arguments, string result), and
* exactly one of the sandbox providers, per declared tool name:
  * ``SANDBOX_DESCRIPTORS: Mapping[str, SandboxToolDescriptor]`` (full
    descriptor, e.g. built by the domain factories), or
  * ``SANDBOX_ARGV_FACTORIES: Mapping[str, ...]`` -- used by the loader to
    build ``process``/``network`` descriptors via the enforcing factories, or
  * ``SANDBOX_REQUEST_FACTORIES: Mapping[str, ...]`` -- used for
    ``filesystem`` descriptors.

``plan_access`` is deliberately left at the ``ToolSpec`` default ``DENY``
(SPEC-003 §5: "注册后可见 ≠ 可执行"; release flows through the granted
permissions, not the loader).
"""

from __future__ import annotations

import importlib
import inspect
import json
import re
import sys
import weakref
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from opensquilla.market.home import opensquilla_home, state_home
from opensquilla.market.plugin_contract import (
    MANIFEST_FILENAME,
    P1_SANDBOX_DOMAIN_REQUIRED,
    PLUGIN_TOOL_SANDBOX_DOMAINS,
    PluginDiagnostic,
    PluginManifest,
    validate_manifest,
)
from opensquilla.paths import default_opensquilla_home
from opensquilla.sandbox.operation_runtime import SandboxToolDescriptor
from opensquilla.skills.hub.lockfile import Lockfile
from opensquilla.tools.registry import ToolRegistry
from opensquilla.tools.types import ToolSpec

__all__ = [
    "PluginLoadReport",
    "load_installed_plugins",
    "unmount_plugin",
    "reset_plugin_loader_state",
]

#: Diagnostic codes owned by the mount phase (contract codes stay in
#: ``plugin_contract``; the P1 code is reused verbatim for descriptor refusals).
MOUNT_PACKAGE_MISSING = "PLUGIN_PACKAGE_MISSING"
MOUNT_MANIFEST_UNREADABLE = "PLUGIN_MANIFEST_UNREADABLE"
MOUNT_ID_MISMATCH = "PLUGIN_ID_MISMATCH"
MOUNT_FORBIDDEN_IMPORT = "PLUGIN_FORBIDDEN_IMPORT"
MOUNT_ENTRY_NOT_IMPORTABLE = "PLUGIN_ENTRY_NOT_IMPORTABLE"
MOUNT_ENTRY_OUTSIDE_PACKAGE = "PLUGIN_ENTRY_OUTSIDE_PACKAGE"
MOUNT_SANDBOX_DESCRIPTOR_MISSING = "PLUGIN_SANDBOX_DESCRIPTOR_MISSING"
MOUNT_SANDBOX_DESCRIPTOR_INVALID = "PLUGIN_SANDBOX_DESCRIPTOR_INVALID"
MOUNT_HANDLER_MISSING = "PLUGIN_HANDLER_MISSING"
MOUNT_NAME_CONFLICT = "PLUGIN_NAME_CONFLICT"
MOUNT_LOCKFILE_UNAVAILABLE = "PLUGIN_MOUNT_LOCKFILE_UNAVAILABLE"
MOUNT_LOCKFILE_MUTATION_BLOCKED = "PLUGIN_MOUNT_LOCKFILE_MUTATION_BLOCKED"

#: Audit op for every mount attempt (SPEC-005 §2 channel, single line per
#: plugin per boot, result ∈ {loaded, failed}).
AUDIT_OP_LOAD = "load"

# ---------------------------------------------------------------------------
# Mount bookkeeping (per-registry ownership, for T8 recheck + unmount)
# ---------------------------------------------------------------------------

# registry -> {listing_id: set(tool_names)}.  Weak keys keep the bookkeeping
# leak-free: a disposed registry forgets its mounts with it, and id()-keyed
# dicts would resurrect stale ownership when CPython recycles addresses
# (which tests do between cases).  Boot wires one long-lived registry.
_owns: weakref.WeakKeyDictionary[ToolRegistry, dict[str, set[str]]] = (
    weakref.WeakKeyDictionary()
)


def _ownership_for(registry: ToolRegistry) -> dict[str, set[str]]:
    return _owns.setdefault(registry, {})


def _names_owned_by(registry: ToolRegistry, listing_id: str) -> set[str]:
    return _ownership_for(registry).get(listing_id, set())


def reset_plugin_loader_state() -> None:
    """Forget every mount. Test/embedded seam: makes a process behave like a
    fresh boot for the mount-time T8 recheck and the import cache purge."""

    _owns.clear()


# ---------------------------------------------------------------------------
# Report type
# ---------------------------------------------------------------------------


@dataclass
class PluginLoadReport:
    """Outcome of one plugin's mount attempt during one boot scan."""

    listing_id: str
    ok: bool = False
    tools_registered: list[str] = field(default_factory=list)
    diagnostics: list[PluginDiagnostic] = field(default_factory=list)
    message: str = ""

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(item.code for item in self.diagnostics)


def _diagnostic(
    code: str,
    message: str,
    *,
    field_name: str = "",
    severity: str = "error",
    hint: str = "",
) -> PluginDiagnostic:
    return PluginDiagnostic(
        code, message, field_name=field_name, severity=severity, hint=hint
    )


# ---------------------------------------------------------------------------
# Lockfile scan + loaded writeback (SPEC-004 §2 market-side fields only)
# ---------------------------------------------------------------------------


def default_lockfile_path() -> Path:
    """The hub lockfile beside the market home (defaults.py:70 parity)."""

    return default_opensquilla_home() / "skills-lock.json"


def discover_plugin_entries(
    lockfile: Lockfile,
) -> list[tuple[str, str, Any]]:
    """``(storage_key, listing_id, entry)`` for every market plugin install.

    Identification follows SPEC-004 §1.1 exactly: the market annotation
    ``extra.kind == "plugin"`` plus ``extra.listing_id``.  Skill entries
    (annotated or not) are never surfaced here.
    """

    found: list[tuple[str, str, Any]] = []
    for key, entry in lockfile.installed.items():
        extras = getattr(entry, "extra", None)
        if not isinstance(extras, dict):
            continue
        if str(extras.get("kind") or "") != "plugin":
            continue
        listing_id = str(extras.get("listing_id") or "")
        if not listing_id:
            continue
        found.append((key, listing_id, entry))
    return found


def _set_loaded(
    lockfile_path: Path, listing_id: str, loaded: bool
) -> list[PluginDiagnostic]:
    """Flip the market ``loaded`` annotation on one plugin's lock entry.

    Uses the hub's own loss-aware ``Lockfile.load``/``save`` (the same public
    write path :meth:`MarketInstallService.reconcile_lockfile` uses for the
    ``kind``/``loaded`` fields) and touches nothing outside SPEC-004 §2's
    market fields.  Returns non-blocking diagnostics when the write could
    not happen; a missing/partial lock never rescinds a mount decision.
    """

    if not lockfile_path.is_file():
        return [
            _diagnostic(
                MOUNT_LOCKFILE_UNAVAILABLE,
                f"No lockfile at {lockfile_path}; loaded={loaded} "
                f"not persisted for {listing_id!r}.",
                severity="warning",
            )
        ]
    diagnostics: list[PluginDiagnostic] = []
    lockfile = Lockfile.load(lockfile_path)
    if lockfile.mutation_blocked:
        return [
            _diagnostic(
                MOUNT_LOCKFILE_MUTATION_BLOCKED,
                "Lockfile is mutation-blocked; run the market reconcile after repairing it.",
                severity="warning",
            )
        ]
    changed = False
    touched = False
    for _key, entry in lockfile.installed.items():
        extras = getattr(entry, "extra", None)
        if not isinstance(extras, dict):
            continue
        if str(extras.get("kind") or "") != "plugin":
            continue
        if str(extras.get("listing_id") or "") != listing_id:
            continue
        touched = True
        if bool(extras.get("loaded")) is not bool(loaded):
            extras["loaded"] = bool(loaded)
            changed = True
    if changed:
        lockfile.save(lockfile_path)
    if not touched:
        diagnostics.append(
            _diagnostic(
                MOUNT_LOCKFILE_UNAVAILABLE,
                f"No plugin lock entry matched listing_id {listing_id!r}; "
                "loaded writeback skipped.",
                severity="warning",
            )
        )
    return diagnostics


# ---------------------------------------------------------------------------
# Per-plugin mount pipeline
# ---------------------------------------------------------------------------


def _plugin_package_dir(home: Path, listing_id: str) -> Path:
    return home / "market" / "installed" / listing_id


def _read_manifest(
    package_dir: Path,
) -> tuple[PluginManifest | None, list[PluginDiagnostic]]:
    manifest_path = package_dir / MANIFEST_FILENAME
    if not manifest_path.is_file():
        return None, [
            _diagnostic(
                MOUNT_PACKAGE_MISSING,
                f"{MANIFEST_FILENAME} is missing from {package_dir}; refusing to mount.",
            )
        ]
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - every parse failure refuses the mount
        return None, [
            _diagnostic(
                MOUNT_MANIFEST_UNREADABLE,
                f"{MANIFEST_FILENAME} could not be parsed: {exc}",
            )
        ]
    manifest, diagnostics = validate_manifest(payload)
    errors = [item for item in diagnostics if item.severity == "error"]
    if manifest is None or errors:
        return None, errors or [
            _diagnostic(MOUNT_MANIFEST_UNREADABLE, "plugin manifest produced no model.")
        ]
    return manifest, [item for item in diagnostics if item.severity != "error"]


def _recheck_forbidden_imports(package_dir: Path) -> list[PluginDiagnostic]:
    """SPEC-003 §3.1 lint, re-run at mount over the bytes on disk.

    The install path linted the *fetched* payload; the mirror is an
    operator-editable directory afterwards, so the guard belongs at mount
    too.  Same rule source as the transaction module (no second lexicon).
    """

    from opensquilla.market.transaction import PLUGIN_FORBIDDEN_IMPORT_RE

    diagnostics: list[PluginDiagnostic] = []
    for path in sorted(package_dir.rglob("*.py")):
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:  # noqa: BLE001 - unreadable file: import will fail loudly
            continue
        for line_no, line in enumerate(text.splitlines(), start=1):
            if PLUGIN_FORBIDDEN_IMPORT_RE.search("\n" + line):
                diagnostics.append(
                    _diagnostic(
                        MOUNT_FORBIDDEN_IMPORT,
                        f"{path.relative_to(package_dir).as_posix()}:{line_no} imports a "
                        "protected OpenSquilla namespace (engine / skills.hub internals); "
                        "the plugin was edited after install and will not mount.",
                        hint="plugins mount only through the registration surface (ADR 0007)",
                    )
                )
    return diagnostics


def _purge_stale_modules(entry: str) -> None:
    """Drop cached modules of the entry's root package before importing.

    A reinstall writes new bytes into the same mirror directory, and test
    homes across one process share real dotted names -- so the mount must
    import what is on disk NOW, not a stale ``sys.modules`` copy.  Foreign
    caches (a same-rooted real site package) are purged too: the containment
    check in :func:`_import_entry` would refuse them anyway, and reloading
    under our ``sys.path`` pin resolves them correctly.
    """

    root = entry.split(".", 1)[0]
    for name in list(sys.modules):
        if name != root and not name.startswith(root + "."):
            continue
        del sys.modules[name]


def _import_entry(package_dir: Path, listing_id: str, entry: str) -> ModuleType:
    """Import ``entry`` (dotted path) resolved against the installed package.

    ``sys.path`` is extended ONLY for the duration of the import and restored
    in ``finally``; the module is then verified to live inside the package
    directory (SPEC-003 §3.1: entry must be inside the plugin package).
    """

    _purge_stale_modules(entry)
    saved_path = list(sys.path)
    try:
        sys.path.insert(0, str(package_dir))
        module = importlib.import_module(entry)
    except ImportError as exc:
        raise ImportError(
            f"entry {entry!r} is not importable from {package_dir}: {exc}"
        ) from exc
    finally:
        sys.path[:] = saved_path
    origin = getattr(module, "__file__", None)
    if origin is None:
        raise ImportError(f"entry {entry!r} resolved to a namespace module outside the package")
    if not Path(origin).resolve().is_relative_to(package_dir.resolve()):
        raise PermissionError(
            f"entry {entry!r} loaded from {origin}, outside the installed package dir"
        )
    return module


def _mapping_attr(module: ModuleType, name: str) -> Mapping[str, Any]:
    value = getattr(module, name, None)
    if isinstance(value, Mapping):
        return value
    return {}


def _build_descriptor(
    module: ModuleType, tool_name: str, sandbox_domain: str
) -> tuple[SandboxToolDescriptor | None, PluginDiagnostic | None]:
    """Resolve + P1-check the enforcing descriptor for one tool.

    Sources, in priority order: an explicit descriptor, an argv factory
    (process/network), a request factory (filesystem).  Anything that is
    not ``enforce=True`` on a contract domain is refused -- the whole point
    of P1 (the ``custom(kind="")`` default and the MCP zero-guard bridge are
    the named counterexamples, SPEC-003 §5).
    """

    descriptors = _mapping_attr(module, "SANDBOX_DESCRIPTORS")
    argv_factories = _mapping_attr(module, "SANDBOX_ARGV_FACTORIES")
    request_factories = _mapping_attr(module, "SANDBOX_REQUEST_FACTORIES")

    descriptor: SandboxToolDescriptor | None = None
    if tool_name in descriptors:
        value = descriptors[tool_name]
        if not isinstance(value, SandboxToolDescriptor):
            return None, _diagnostic(
                MOUNT_SANDBOX_DESCRIPTOR_INVALID,
                f"SANDBOX_DESCRIPTORS[{tool_name!r}] is not a SandboxToolDescriptor.",
                field_name=f"tools[{tool_name}].sandbox",
            )
        descriptor = value
    elif sandbox_domain in ("process", "network") and tool_name in argv_factories:
        factory = argv_factories[tool_name]
        if sandbox_domain == "process":
            descriptor = SandboxToolDescriptor.process(kind=tool_name, argv_factory=factory)
        else:
            request_factory = request_factories.get(tool_name)
            descriptor = SandboxToolDescriptor.network(
                kind=tool_name,
                argv_factory=factory,
                request_factory=request_factory if callable(request_factory) else None,
            )
    elif sandbox_domain == "filesystem" and tool_name in request_factories:
        descriptor = SandboxToolDescriptor.filesystem(
            kind=tool_name, request_factory=request_factories[tool_name]
        )
    else:
        return None, _diagnostic(
            MOUNT_SANDBOX_DESCRIPTOR_MISSING,
            f"tool {tool_name!r} declares sandbox_domain={sandbox_domain!r} but the "
            "implementation provides no enforcing descriptor (P1: no implicit "
            "non-enforcing sandbox).",
            field_name=f"tools[{tool_name}].sandbox",
            hint="expose SANDBOX_DESCRIPTORS / SANDBOX_ARGV_FACTORIES / SANDBOX_REQUEST_FACTORIES",
        )

    if (
        descriptor.domain != sandbox_domain
        or descriptor.domain not in PLUGIN_TOOL_SANDBOX_DOMAINS
        or not descriptor.enforce
    ):
        return None, _diagnostic(
            P1_SANDBOX_DOMAIN_REQUIRED,
            f"tool {tool_name!r} resolved a descriptor with domain="
            f"{descriptor.domain!r} enforce={descriptor.enforce!r}; P1 requires an "
            f"enforcing descriptor on domain {sandbox_domain!r}.",
            field_name=f"tools[{tool_name}].sandbox",
        )
    return descriptor, None


def _normalize_parameters(declared: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Accept both shapes of ``tools[].parameters``.

    ToolSpec.parameters is the JSON-Schema *properties* dict (types.py:420);
    manifests commonly carry the whole schema object (the demo does).  A full
    schema is unpacked to (properties, required); a bare properties map is
    passed through with an empty required list.
    """

    if not isinstance(declared, Mapping):
        return {}, []
    properties = declared.get("properties")
    if isinstance(properties, Mapping):
        required = declared.get("required")
        required_list = (
            [str(item) for item in required]
            if isinstance(required, Iterable) and not isinstance(required, (str, bytes))
            else []
        )
        return dict(properties), required_list
    return dict(declared), []


def _wrap_handler(tool_name: str, raw: Any) -> Any:
    """Bind one implementation callable to the ToolHandler contract
    (async callable, kwargs in, str out)."""

    async def _handler(**kwargs: Any) -> str:
        outcome = raw(**kwargs)
        if inspect.isawaitable(outcome):
            outcome = await outcome
        if isinstance(outcome, str):
            return outcome
        return json.dumps(outcome, ensure_ascii=False, default=str)

    _handler.__name__ = f"plugin_{re.sub(r'[^0-9a-zA-Z]+', '_', tool_name)}"
    return _handler


def _load_plugin(
    registry: ToolRegistry,
    listing_id: str,
    package_dir: Path,
    *,
    actor: str,
) -> PluginLoadReport:
    """Mount one plugin or refuse it -- never partially."""

    report = PluginLoadReport(listing_id=listing_id)

    def refuse(diags: Iterable[PluginDiagnostic], message: str) -> PluginLoadReport:
        report.diagnostics.extend(diags)
        report.message = message
        report.ok = False
        return report

    manifest, manifest_diags = _read_manifest(package_dir)
    if manifest is None:
        return refuse(
            manifest_diags, f"plugin {listing_id!r} manifest failed SPEC-003 validation."
        )
    # SPEC-004 §1.1 consistency guard: mirror dir key ↔ manifest id.
    if manifest.id != listing_id:
        return refuse(
            [
                _diagnostic(
                    MOUNT_ID_MISMATCH,
                    f"plugin.json declares id {manifest.id!r} but is installed "
                    f"under {listing_id!r}.",
                )
            ],
            f"plugin {listing_id!r} fails the install-consistency guard.",
        )
    import_diags = _recheck_forbidden_imports(package_dir)
    if import_diags:
        return refuse(import_diags, f"plugin {listing_id!r} tripped the forbidden-import guard.")

    if not manifest.entry:
        # Nothing importable: a pure listing (persona-style) plugin mounts as
        # a no-op success only when it declares no mount surface; anything
        # with tools would already have failed validation (ENTRY_REQUIRED).
        report.ok = True
        report.message = "no entry declared; nothing to mount."
        return report

    try:
        module = _import_entry(package_dir, listing_id, manifest.entry)
    except Exception as exc:  # noqa: BLE001 - any import failure refuses this mount
        code = (
            MOUNT_ENTRY_OUTSIDE_PACKAGE
            if isinstance(exc, PermissionError)
            else MOUNT_ENTRY_NOT_IMPORTABLE
        )
        return refuse(
            [_diagnostic(code, str(exc))],
            f"plugin {listing_id!r} entry could not be imported.",
        )

    # -- build every registration BEFORE mutating the registry (all-or-none) --
    handlers = _mapping_attr(module, "HANDLERS")
    specs: list[ToolSpec] = []
    pairs: list[tuple[ToolSpec, Any]] = []
    for tool in manifest.tools:
        descriptor, diag = _build_descriptor(module, tool.name, tool.sandbox_domain)
        if diag is not None or descriptor is None:
            return refuse([diag] if diag else [], f"plugin {listing_id!r} P1 descriptor refusal.")
        raw_handler = handlers.get(tool.name)
        if not callable(raw_handler):
            return refuse(
                [
                    _diagnostic(
                        MOUNT_HANDLER_MISSING,
                        f"HANDLERS[{tool.name!r}] is missing or not callable in "
                        f"entry {manifest.entry!r}.",
                        field_name=f"tools[{tool.name}]",
                    )
                ],
                f"plugin {listing_id!r} has no handler for {tool.name!r}.",
            )
        parameters, required = _normalize_parameters(tool.parameters)
        spec = ToolSpec(
            name=tool.name,
            description=tool.description or f"{manifest.name} :: {tool.name}",
            parameters=parameters,
            required=required,
            sandbox=descriptor,
            # plan_access stays DENY (SPEC-003 §5): visible != executable;
            # release flows through granted permissions, never here.
        )
        specs.append(spec)
        pairs.append((spec, _wrap_handler(tool.name, raw_handler)))

    # -- T8 mount-time recheck against the LIVE registry --
    owned = _names_owned_by(registry, listing_id)
    for spec in specs:
        existing = registry.get(spec.name)
        if existing is not None and spec.name not in owned:
            return refuse(
                [
                    _diagnostic(
                        MOUNT_NAME_CONFLICT,
                        f"tool name {spec.name!r} is already registered by another source; "
                        "mount-time T8 recheck refuses (same-name registration is "
                        "warning-only in the registry, SPEC-005 §2).",
                        field_name=f"tools[{spec.name}]",
                    )
                ],
                f"plugin {listing_id!r} collides with a live tool name.",
            )

    # -- commit: replace own prior mounts (restart-in-process idempotency) --
    for stale_name in sorted(owned - {spec.name for spec in specs}):
        registry.unregister(stale_name)
    for spec, handler in pairs:
        registry.register(spec, handler)
    _ownership_for(registry)[listing_id] = {spec.name for spec in specs}

    report.ok = True
    report.tools_registered = sorted(spec.name for spec in specs)
    report.message = f"mounted {len(specs)} tool(s) from plugin {listing_id!r}."
    return report


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------


def load_installed_plugins(
    registry: ToolRegistry,
    *,
    home: Path | None = None,
    lockfile_path: Path | None = None,
    actor: str = "gateway.boot",
) -> list[PluginLoadReport]:
    """Boot-time scan: mount every installed market plugin, audited.

    Called from the gateway boot (one minimal hook) and from tests against a
    fresh ``ToolRegistry`` + ``OPENSQUILLA_STATE_DIR`` home.  Every entry is
    independent; one broken plugin never blocks the others or the boot.
    """

    from opensquilla.market.transaction import write_market_audit_line

    if home is not None:
        # Explicit root keeps the historic single-door semantics used by the
        # tests and any caller that already resolved a home itself.
        market_root = home
        lock_default = home / "skills-lock.json"
    else:
        # Dual-domain default (F6/SPEC-004 §2): the install mirror lives in
        # the MARKET domain (OPEN_SQUILLA_HOME honoured, same door as
        # transaction.market_home), while the lockfile stays in the STATE
        # domain so we read the very lock the hub/gateway annotate.
        market_root = opensquilla_home()
        lock_default = state_home() / "skills-lock.json"
    lock_path = lockfile_path if lockfile_path is not None else lock_default
    reports: list[PluginLoadReport] = []
    if not lock_path.is_file():
        return reports
    lockfile = Lockfile.load(lock_path)
    for _key, listing_id, _entry in discover_plugin_entries(lockfile):
        package_dir = _plugin_package_dir(market_root, listing_id)
        report = _load_plugin(registry, listing_id, package_dir, actor=actor)
        writeback = _set_loaded(lock_path, listing_id, report.ok)
        report.diagnostics.extend(writeback)
        write_market_audit_line(
            op=AUDIT_OP_LOAD,
            listing=None,
            result="loaded" if report.ok else "failed",
            listing_id=listing_id,
            actor=actor,
            diagnostics=report.diagnostics,
            extra={"tools": report.tools_registered} if report.ok else None,
        )
        reports.append(report)
    return reports


def unmount_plugin(
    registry: ToolRegistry, listing_id: str, *, home: Path | None = None
) -> list[str]:
    """Remove one plugin's mounted tools (uninstall symmetry at runtime).

    Returns the tool names that were actually unregistered.  The boot scan
    gives the durable half of SPEC-004 §1.1 'uninstall ⇒ no remount' (the
    lock entry and mirror are gone); this closes the live half: a gateway
    that uninstalled mid-session must not keep serving the plugin's tools.
    """

    owned = _names_owned_by(registry, listing_id)
    removed: list[str] = []
    for name in sorted(owned):
        if registry.unregister(name):
            removed.append(name)
    bookkeeping = _ownership_for(registry)
    bookkeeping.pop(listing_id, None)
    # Purge the entry modules this plugin owned so a reinstall of a new
    # version does not reuse stale code inside the same process.
    package_dir = _plugin_package_dir(
        home if home is not None else opensquilla_home(), listing_id
    )
    if package_dir.is_dir():
        manifest, _diags = _read_manifest(package_dir)
        if manifest is not None and manifest.entry:
            _purge_stale_modules(manifest.entry)
    return removed
