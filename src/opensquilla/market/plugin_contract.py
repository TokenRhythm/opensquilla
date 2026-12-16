"""SPEC-003 plugin contract: manifest model + declaration-time checks.

This module is the *typed interface* half of the plugin-format contract
(specs/SPEC-003-plugin-contract.md, CONDITIONAL-APPROVED 1.0).  It defines
what a ``plugin.json`` is allowed to say -- dataclasses, the field-status
table, and the rules the spike evidence pinned down.  It deliberately
contains **no loader, no installer and no runtime integration**: loading is
SPEC-004's transaction, surfaces are SPEC-006's, and the engine registration
surfaces this contract targets (``ToolRegistry.register``,
``SlashCommandRegistry``, the ``@_d.method`` RPC decorators) are only cited
here, never imported -- engine and hub internals stay zero-diff (ADR 0007).

Status per mount surface (spike S1-S4, specs/spikes/, adopted by the captain):

* ``tools``     -- installable, but only with an explicit
  :class:`SandboxToolDescriptor` whose domain is one of
  ``PLUGIN_TOOL_SANDBOX_DOMAINS`` (P1, amendment R2).  The bare
  ``ToolSpec.sandbox`` default is ``custom(kind="")`` with ``enforce=False``
  (tools/types.py:431-433); the MCP bridge shipping no sandbox argument is
  the live zero-guard counterexample (mcp/discovery.py:85-90).  The market
  lint therefore refuses ``domain == "custom"`` outright.
* ``commands``  -- CONDITIONAL (amendment R3).  The command table is built
  from a constructor tuple (engine/commands.py:183-235), the REPL executes a
  hardcoded if-chain, and the RPC method table is locked at import time by
  ``validate_classification`` (gateway/rpc/registry.py:600-649).  v1 only
  allows declaring a *reference* to an already-registered RPC method
  (``kind="rpc"``); ``repl_executable`` stays False until the upstream
  registration-API PR (S2 §4, ~10 neutral lines) lands.
* ``hooks``     -- reserved / not-wired (amendment R4).  ``TurnHook`` has zero
  call sites; the ``ToolHook`` fan-out exists (tools/dispatch.py:2969) but no
  production call site passes ``tool_hooks`` (boot.py:280/:2542/:4801,
  runtime.py:8019), so a registered hook would silently never run.  The
  schema keeps the field, validation emits a warning diagnostic, and
  :attr:`PluginHooksDecl.wired` documents the activation condition.
* ``rpc_methods`` -- forbidden in v1 (same import-time lock as above); the
  schema refuses the key so a plugin author learns it at manifest-parse
  time, not at load time.

Provenance wording (amendment R1a): ``origin_trace`` is a **ToolCall** field
(tool_boundary.py:36) filled from the model output and consumed by the
injection guard; ``ToolSpec`` has no such field.  Listing-side provenance in
this contract is therefore named ``source_id`` (SPEC-001 ``source.adapter`` /
``source.identifier``) and never borrows the ``origin_trace`` name.

Follows the SPEC-001 house rules (src/opensquilla/market/contracts.py):
unknown fields are preserved in ``extra`` and re-emitted (loss-aware);
required fields fail closed with :class:`PluginManifestError` carrying every
field-level diagnostic; stdlib only (SPEC-000 V5); no absolute paths and no
corpus-specific identifiers (ADR 0004 PR-neutrality red line).
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

__all__ = [
    "COMMAND_EXECUTION_KINDS",
    "ENTRY_RE",
    "HOOK_NAME_RE",
    "MANIFEST_FILENAME",
    "MANIFEST_SCHEMA_VERSION",
    "NAME_CONFLICT_CHECK",
    "PLUGIN_COMMAND_NAME_RE",
    "PLUGIN_ID_RE",
    "PLUGIN_TOOL_SANDBOX_DOMAINS",
    "P1_SANDBOX_DOMAIN_REQUIRED",
    "PERMISSION_NAME_RE",
    "REPL_EXECUTION_AVAILABLE",
    "TOOL_NAME_RE",
    "CommandExecutionDecl",
    "CommandStatus",
    "HooksStatus",
    "PluginCommandDecl",
    "PluginHookDecl",
    "PluginHooksDecl",
    "PluginManifest",
    "PluginManifestError",
    "PluginManifestWarning",
    "PluginPermissionDecl",
    "PluginToolDecl",
    "ToolStatus",
    "parse_manifest",
    "parse_manifest_strict",
    "validate_manifest",
]

# ---------------------------------------------------------------------------
# Format constants (SPEC-003 §3)
# ---------------------------------------------------------------------------

#: File name inside a plugin package directory.
MANIFEST_FILENAME = "plugin.json"

#: The only schema version v1 defines.
MANIFEST_SCHEMA_VERSION = 1

#: Listing/manifest ``id`` -- deliberately the *same* pattern as SPEC-001
#: ``ID_RE`` so plugin ids and listing ids live in one namespace (SPEC-003 §3.2).
PLUGIN_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,127}$")

#: ``entry`` is a dotted module path importable from the installed package.
ENTRY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\.[A-Za-z_][A-Za-z0-9_]*)*$")

#: Command word (without the leading slash) declared in ``commands[].name``.
PLUGIN_COMMAND_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

#: Tool name declared in ``tools[].name`` -- matches the registry lookup key.
TOOL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

#: Hook identifier declared in ``hooks[]``.
HOOK_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")

#: Capability identifier declared in ``permissions.requested``.
PERMISSION_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._:-]{0,63}$")

#: P1 (amendment R2): domains whose descriptor factories default to
#: ``enforce=True`` (sandbox/operation_runtime.py:272/:294/:315).
PLUGIN_TOOL_SANDBOX_DOMAINS = frozenset({"process", "filesystem", "network"})

#: P1 rule id, consumed by ``_tools/spec_lint.py`` and the market validator.
P1_SANDBOX_DOMAIN_REQUIRED = "PLUGIN_TOOL_SANDBOX_MISSING"

#: SPEC-005 clause (README §2 / amendment R2): the market must check the
#: declared tool/command names against built-ins *and* already-installed
#: plugins at install time -- ``ToolRegistry.register`` is warning-only for
#: name collisions (tools/registry.py:60).
NAME_CONFLICT_CHECK = "PLUGIN_NAME_CONFLICT_CHECK"

#: S2 finding: the REPL if-chains (slash_standalone.py:703,
#: slash_gateway.py:321/:756) do not consume the registry at runtime, so no
#: plugin command word is REPL-executable until the upstream PR lands.
REPL_EXECUTION_AVAILABLE = False


class ToolStatus(StrEnum):
    """SPEC-003 §3.2 status of the ``tools`` mount surface (spike S1)."""

    INSTALLABLE = "installable"


class CommandStatus(StrEnum):
    """SPEC-003 §3.2 status of the ``commands`` mount surface (spike S2)."""

    CONDITIONAL = "conditional"


class HooksStatus(StrEnum):
    """SPEC-003 §3.2 status of the ``hooks`` mount surface (spike S3)."""

    RESERVED_NOT_WIRED = "reserved_not_wired"


#: Field-status table, machine-readable twin of SPEC-003 §3.2.
FIELD_STATUS: Mapping[str, str] = {
    "tools": ToolStatus.INSTALLABLE.value,
    "commands": CommandStatus.CONDITIONAL.value,
    "hooks": HooksStatus.RESERVED_NOT_WIRED.value,
    "rpc_methods": "forbidden_v1",
}

#: v1 only allows referencing an existing RPC method from a command
#: declaration (amendment R3); ``local`` would need the REPL if-chain branch.
COMMAND_EXECUTION_KINDS = frozenset({"rpc"})


# ---------------------------------------------------------------------------
# Errors (SPEC-001 house style: diagnostics list + fail-closed required fields)
# ---------------------------------------------------------------------------


class PluginManifestWarning(UserWarning):
    """Base for non-blocking manifest observations (kept for typing)."""


@dataclass(frozen=True)
class PluginDiagnostic:
    """One machine-readable manifest observation.

    Mirrors SPEC-001 ``market.contracts.Diagnostic`` (code / severity / phase
    / field / hint) without importing it, so this module stays a leaf the
    future loader can import on its own.
    """

    code: str
    message: str
    field_name: str = ""
    severity: str = "error"
    hint: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "field": self.field_name,
            "severity": self.severity,
            "hint": self.hint,
        }


class PluginManifestError(ValueError):
    """A plugin manifest broke the contract; carries every field diagnostic."""

    def __init__(self, message: str, diagnostics: Sequence[PluginDiagnostic] = ()) -> None:
        self.message = message
        self.diagnostics: tuple[PluginDiagnostic, ...] = tuple(diagnostics)
        fields = ", ".join(
            dict.fromkeys(item.field_name for item in self.diagnostics if item.field_name)
        )
        super().__init__(f"{message}: {fields}" if fields else message)

    def codes(self) -> tuple[str, ...]:
        return tuple(item.code for item in self.diagnostics)

    def fields(self) -> tuple[str, ...]:
        return tuple(item.field_name for item in self.diagnostics)


# ---------------------------------------------------------------------------
# Declaration model (SPEC-003 §3.2 -- dataclasses only, no behavior beyond
# shape validation performed by validate_manifest)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PluginToolDecl:
    """One tool a plugin contributes (``tools[]``).

    ``sandbox_domain`` is the P1 declaration: the domain of the
    ``SandboxToolDescriptor`` the implementation must pass to
    ``ToolRegistry.register`` -- one of ``PLUGIN_TOOL_SANDBOX_DOMAINS``.  It
    is a *string* here on purpose: this contract must not import the engine's
    descriptor type, only require that the loader constructs one explicitly
    (never the ``custom(kind="")`` default, which carries ``enforce=False``).
    """

    name: str
    description: str = ""
    sandbox_domain: str = ""
    parameters: Mapping[str, Any] = field(default_factory=dict)
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class CommandExecutionDecl:
    """Per-surface execution binding of a command (S2 §5 shape).

    v1: ``kind`` must be ``"rpc"`` and ``rpc_method`` must reference an
    **already registered** RPC method -- the method table is locked at import
    time (gateway/rpc/registry.py:600-649), so a plugin may not bring a new
    method name in v1.
    """

    kind: str = "rpc"
    rpc_method: str = ""


@dataclass(frozen=True)
class PluginCommandDecl:
    """One slash command a plugin declares (``commands[]``).

    ``repl_executable`` is a *fact flag*, not a wish: the market sets it from
    :data:`REPL_EXECUTION_AVAILABLE` (False until the upstream S2 §4 PR is
    merged).  ``install_hint`` is the user-facing wording SPEC-003 §3.3
    mandates so install output never promises a command that will not appear
    in the REPL.
    """

    name: str
    execution: Mapping[str, CommandExecutionDecl] = field(default_factory=dict)
    usage: str = ""
    repl_executable: bool = REPL_EXECUTION_AVAILABLE
    install_hint: str = (
        "命令面依赖上游注册 API，当前仅 channel/web 可用（SPEC-003 §3.3 / spike S2）"
    )
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PluginHookDecl:
    """One hook a plugin declares (``hooks[]`` entry; v1 accepts bare names too)."""

    name: str
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PluginHooksDecl:
    """Aggregate view of the ``hooks`` field (amendment R4).

    ``wired`` mirrors reality: False in v1 (no production fan-out feeds
    hooks).  ``activation_condition`` records the exact upstream change that
    would flip it -- either boot passing ``tool_hooks`` into
    ``build_tool_handler``, or TurnHook gaining a fan-out.
    """

    hooks: tuple[PluginHookDecl, ...] = ()
    wired: bool = False
    activation_condition: str = (
        "上游将 tool_hooks 接进 boot 装配（gateway/boot.py 调用点传参）"
        "或补齐 TurnHook 扇出（specs/spikes/s3-hook-surface.md §2.2）"
    )


@dataclass(frozen=True)
class PluginPermissionDecl:
    """P2: requested vs granted are two fields, never merged (SPEC-003 §5).

    ``requested`` comes from the manifest (plugin author).  ``granted`` is
    filled by the install transaction after human confirmation and is what
    SPEC-004 writes into the lockfile as ``permissions_granted`` -- this
    contract only models the pair, it never grants anything.
    """

    requested: tuple[str, ...] = ()
    granted: tuple[str, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PluginManifest:
    """The parsed ``plugin.json`` (SPEC-003 §3.2).

    Required: ``schema_version``, ``id``, ``name``.  ``entry`` is required
    whenever ``tools`` or ``commands`` are present (without an entry module
    there is nothing to register).  Unknown top-level keys are preserved in
    :attr:`extra` and re-emitted by :meth:`to_payload` (I3 loss-aware).
    """

    schema_version: int
    id: str
    name: str
    version: str = ""
    entry: str = ""
    description: str | Mapping[str, str] = ""
    permissions: PluginPermissionDecl = field(default_factory=PluginPermissionDecl)
    tools: tuple[PluginToolDecl, ...] = ()
    commands: tuple[PluginCommandDecl, ...] = ()
    hooks: PluginHooksDecl = field(default_factory=PluginHooksDecl)
    extra: Mapping[str, Any] = field(default_factory=dict)

    # -- derived views ------------------------------------------------------

    @property
    def tool_status(self) -> str:
        return FIELD_STATUS["tools"]

    @property
    def command_status(self) -> str:
        return FIELD_STATUS["commands"]

    @property
    def hooks_status(self) -> str:
        return FIELD_STATUS["hooks"]


# ---------------------------------------------------------------------------
# Validation (declaration-time only; the loader itself is SPEC-004 territory)
# ---------------------------------------------------------------------------

_TOP_LEVEL_FIELDS = frozenset(
    {
        "schema_version",
        "id",
        "name",
        "version",
        "entry",
        "description",
        "permissions",
        "tools",
        "commands",
        "hooks",
        "extra",
    }
)

_MAX_VERSION_LENGTH = 32  # SPEC-001 §4: free-form version, no semver (ADR 0006)
_MAX_NAME_LENGTH = 128


def _diagnostic(
    sink: list[PluginDiagnostic],
    code: str,
    message: str,
    *,
    field_name: str = "",
    severity: str = "error",
    hint: str = "",
) -> None:
    sink.append(
        PluginDiagnostic(code, message, field_name=field_name, severity=severity, hint=hint)
    )


def _check_pattern(
    value: object,
    pattern: re.Pattern[str],
    *,
    field_name: str,
    code: str,
    message: str,
    sink: list[PluginDiagnostic],
    required: bool = True,
) -> str:
    if not isinstance(value, str) or not value:
        if required:
            _diagnostic(sink, code, message, field_name=field_name)
        return ""
    if not pattern.match(value):
        _diagnostic(sink, code, message, field_name=field_name)
    return value


def validate_manifest(payload: object) -> tuple[PluginManifest, list[PluginDiagnostic]]:
    """Parse and validate a ``plugin.json`` payload.

    Returns the manifest (``None`` cast aside -- callers wanting exceptions
    use :func:`parse_manifest_strict`) plus every diagnostic found.  Errors
    are fail-closed; the ``hooks`` warning (``PLUGIN_HOOKS_NOT_WIRED``) is
    severity="warning" by SPEC-003 §3.4: silent no-op hooks are the worst DX,
    so declaring hooks is legal but must be surfaced to the user.
    """

    diagnostics: list[PluginDiagnostic] = []
    if not isinstance(payload, Mapping):
        _diagnostic(diagnostics, "PLUGIN_MANIFEST_NOT_OBJECT", "plugin.json must be a JSON object")
        return None, diagnostics  # type: ignore[return-value]

    schema_version = payload.get("schema_version")
    if schema_version != MANIFEST_SCHEMA_VERSION:
        _diagnostic(
            diagnostics,
            "PLUGIN_MANIFEST_SCHEMA_VERSION_UNSUPPORTED",
            f"schema_version must be {MANIFEST_SCHEMA_VERSION}",
            field_name="schema_version",
        )

    manifest_id = _check_pattern(
        payload.get("id"), PLUGIN_ID_RE, field_name="id",
        code="PLUGIN_ID_INVALID", message="id must match SPEC-001 ID_RE", sink=diagnostics,
    )
    name = payload.get("name")
    if not isinstance(name, str) or not name or len(name) > _MAX_NAME_LENGTH:
        _diagnostic(
            diagnostics, "PLUGIN_NAME_INVALID",
            f"name is required, a string of 1..{_MAX_NAME_LENGTH} chars",
            field_name="name",
        )

    version = payload.get("version", "")
    if not isinstance(version, str) or len(version) > _MAX_VERSION_LENGTH:
        _diagnostic(
            diagnostics, "PLUGIN_VERSION_INVALID",
            f"version must be a string of at most {_MAX_VERSION_LENGTH} chars "
            "(free-form; no semver check -- ADR 0006)",
            field_name="version",
        )

    entry = payload.get("entry", "")
    if not isinstance(entry, str):
        entry = ""
        _diagnostic(
            diagnostics, "PLUGIN_ENTRY_INVALID", "entry must be a string", field_name="entry"
        )
    elif entry and not ENTRY_RE.match(entry):
        _diagnostic(
            diagnostics, "PLUGIN_ENTRY_INVALID",
            "entry must be a dotted module path inside the package",
            field_name="entry",
        )

    description = payload.get("description", "")
    if isinstance(description, Mapping):
        bad = [key for key, value in description.items() if not isinstance(value, str)]
        if bad:
            _diagnostic(
                diagnostics, "PLUGIN_DESCRIPTION_I18N_INVALID",
                "description i18n values must be strings", field_name="description",
            )
    elif not isinstance(description, str):
        _diagnostic(
            diagnostics, "PLUGIN_DESCRIPTION_INVALID",
            "description must be a string or an i18n object", field_name="description",
        )

    # -- permissions (P2) ----------------------------------------------------
    permissions = PluginPermissionDecl()
    raw_perms = payload.get("permissions", {})
    if not isinstance(raw_perms, Mapping):
        _diagnostic(
            diagnostics, "PLUGIN_PERMISSIONS_INVALID",
            "permissions must be an object with requested/granted lists",
            field_name="permissions",
        )
    else:
        def _perm_list(key: str) -> tuple[str, ...]:
            value = raw_perms.get(key, [])
            if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
                _diagnostic(
                    diagnostics, "PLUGIN_PERMISSIONS_INVALID",
                    f"permissions.{key} must be a list of strings",
                    field_name=f"permissions.{key}",
                )
                return ()
            out: list[str] = []
            for item in value:
                if not isinstance(item, str) or not PERMISSION_NAME_RE.match(item):
                    _diagnostic(
                        diagnostics, "PLUGIN_PERMISSION_NAME_INVALID",
                        "permission names must match ^[a-z0-9][a-z0-9._:-]{0,63}$",
                        field_name=f"permissions.{key}",
                    )
                    continue
                out.append(item)
            return tuple(out)

        requested = _perm_list("requested")
        granted = _perm_list("granted")
        if granted:
            # The manifest is the author's claim; only the install
            # transaction may fill granted (SPEC-003 §5 P2).
            _diagnostic(
                diagnostics, "PLUGIN_PERMISSIONS_GRANTED_IN_MANIFEST",
                "permissions.granted must be empty in plugin.json; "
                "it is filled by the install transaction (P2)",
                field_name="permissions.granted",
            )
        unknown_perms = {key for key in raw_perms if key not in {"requested", "granted"}}
        permissions = PluginPermissionDecl(
            requested=requested, granted=granted,
            extra={key: raw_perms[key] for key in sorted(unknown_perms)},
        )

    # -- tools (P1) -----------------------------------------------------------
    tools: list[PluginToolDecl] = []
    raw_tools = payload.get("tools", [])
    if not isinstance(raw_tools, Sequence) or isinstance(raw_tools, (str, bytes)):
        _diagnostic(diagnostics, "PLUGIN_TOOLS_INVALID", "tools must be a list", field_name="tools")
        raw_tools = []
    seen_tool_names: set[str] = set()
    for index, item in enumerate(raw_tools):
        path = f"tools[{index}]"
        if not isinstance(item, Mapping):
            _diagnostic(
                diagnostics, "PLUGIN_TOOLS_INVALID", f"{path} must be an object", field_name=path
            )
            continue
        tool_name = item.get("name")
        if not isinstance(tool_name, str) or not TOOL_NAME_RE.match(tool_name or ""):
            _diagnostic(
                diagnostics, "PLUGIN_TOOL_NAME_INVALID",
                f"{path}.name must match ^[a-z0-9][a-z0-9._-]{{0,63}}$",
                field_name=f"{path}.name",
            )
            continue
        if tool_name in seen_tool_names:
            _diagnostic(
                diagnostics, "PLUGIN_TOOL_DUPLICATE",
                f"duplicate tool name {tool_name!r} "
                f"(install-time conflict check: {NAME_CONFLICT_CHECK})",
                field_name=f"{path}.name",
            )
            continue
        seen_tool_names.add(tool_name)
        domain = item.get("sandbox_domain", "")
        if domain is None:
            domain = ""
        if not isinstance(domain, str):
            _diagnostic(
                diagnostics, P1_SANDBOX_DOMAIN_REQUIRED,
                f"{path}.sandbox_domain must be one of {sorted(PLUGIN_TOOL_SANDBOX_DOMAINS)}",
                field_name=f"{path}.sandbox_domain",
            )
        elif domain == "custom":
            # P1 / R2: custom ships enforce=False (tools/types.py:431-433);
            # the MCP bridge is the cautionary tale (mcp/discovery.py:85-90).
            _diagnostic(
                diagnostics, P1_SANDBOX_DOMAIN_REQUIRED,
                f"{path}.sandbox_domain='custom' is refused: plugin tools must carry "
                "an explicit enforcing descriptor (P1)",
                field_name=f"{path}.sandbox_domain",
                hint=(
                    "declare process/filesystem/network; "
                    "'custom' maps to the non-enforcing default"
                ),
            )
        elif domain and domain not in PLUGIN_TOOL_SANDBOX_DOMAINS:
            _diagnostic(
                diagnostics, P1_SANDBOX_DOMAIN_REQUIRED,
                f"{path}.sandbox_domain must be one of {sorted(PLUGIN_TOOL_SANDBOX_DOMAINS)}",
                field_name=f"{path}.sandbox_domain",
            )
        elif not domain:
            _diagnostic(
                diagnostics, P1_SANDBOX_DOMAIN_REQUIRED,
                f"{path}.sandbox_domain is required (P1: no implicit non-enforcing sandbox)",
                field_name=f"{path}.sandbox_domain",
            )
        known = {"name", "description", "sandbox_domain", "parameters"}
        tools.append(
            PluginToolDecl(
                name=tool_name,
                description=(
                    item.get("description", "")
                    if isinstance(item.get("description", ""), str)
                    else ""
                ),
                sandbox_domain=domain if isinstance(domain, str) else "",
                parameters=(
                    item.get("parameters", {})
                    if isinstance(item.get("parameters", {}), Mapping)
                    else {}
                ),
                extra={key: value for key, value in item.items() if key not in known},
            )
        )

    # -- commands (CONDITIONAL, R3) --------------------------------------------
    commands: list[PluginCommandDecl] = []
    raw_commands = payload.get("commands", [])
    if not isinstance(raw_commands, Sequence) or isinstance(raw_commands, (str, bytes)):
        _diagnostic(
            diagnostics,
            "PLUGIN_COMMANDS_INVALID",
            "commands must be a list",
            field_name="commands",
        )
        raw_commands = []
    seen_command_names: set[str] = set()
    for index, item in enumerate(raw_commands):
        path = f"commands[{index}]"
        if not isinstance(item, Mapping):
            _diagnostic(
                diagnostics,
                "PLUGIN_COMMANDS_INVALID",
                f"{path} must be an object",
                field_name=path,
            )
            continue
        command_name = item.get("name")
        if not isinstance(command_name, str) or not PLUGIN_COMMAND_NAME_RE.match(
            command_name or ""
        ):
            _diagnostic(
                diagnostics, "PLUGIN_COMMAND_NAME_INVALID",
                f"{path}.name must match ^[a-z0-9][a-z0-9._-]{{0,63}}$ (no leading slash)",
                field_name=f"{path}.name",
            )
            continue
        if command_name in seen_command_names:
            _diagnostic(
                diagnostics, "PLUGIN_COMMAND_DUPLICATE",
                f"duplicate command {command_name!r} "
                "(SlashCommandRegistry raises on duplicate words; market refuses)",
                field_name=f"{path}.name",
            )
            continue
        seen_command_names.add(command_name)
        executions: dict[str, CommandExecutionDecl] = {}
        raw_execution = item.get("execution", {})
        if not isinstance(raw_execution, Mapping) or not raw_execution:
            _diagnostic(
                diagnostics, "PLUGIN_COMMAND_EXECUTION_INVALID",
                f"{path}.execution must be a non-empty surface map",
                field_name=f"{path}.execution",
            )
        else:
            for surface, binding in raw_execution.items():
                if not isinstance(binding, Mapping):
                    _diagnostic(
                        diagnostics, "PLUGIN_COMMAND_EXECUTION_INVALID",
                        f"{path}.execution.{surface} must be an object",
                        field_name=f"{path}.execution.{surface}",
                    )
                    continue
                kind = binding.get("kind", "rpc")
                if kind not in COMMAND_EXECUTION_KINDS:
                    _diagnostic(
                        diagnostics, "PLUGIN_COMMAND_KIND_UNSUPPORTED",
                        f"{path}.execution.{surface}.kind={kind!r} is not allowed in v1: "
                        "only 'rpc' referencing an existing method (S2/R3)",
                        field_name=f"{path}.execution.{surface}.kind",
                    )
                    continue
                rpc_method = binding.get("rpc_method", "")
                if not isinstance(rpc_method, str) or not rpc_method:
                    _diagnostic(
                        diagnostics, "PLUGIN_COMMAND_RPC_METHOD_REQUIRED",
                        f"{path}.execution.{surface}.rpc_method must reference an "
                        "already-registered RPC method (table locked at import -- "
                        "gateway/rpc/registry.py:600-649)",
                        field_name=f"{path}.execution.{surface}.rpc_method",
                    )
                    continue
                executions[str(surface)] = CommandExecutionDecl(kind="rpc", rpc_method=rpc_method)
        known_cmd = {"name", "execution", "usage"}
        commands.append(
            PluginCommandDecl(
                name=command_name,
                execution=executions,
                usage=item.get("usage", "") if isinstance(item.get("usage", ""), str) else "",
                extra={key: value for key, value in item.items() if key not in known_cmd},
            )
        )

    # -- hooks (reserved, R4) ---------------------------------------------------
    raw_hooks = payload.get("hooks", [])
    hooks: list[PluginHookDecl] = []
    if not isinstance(raw_hooks, Sequence) or isinstance(raw_hooks, (str, bytes)):
        _diagnostic(
            diagnostics,
            "PLUGIN_HOOKS_INVALID",
            "hooks must be a list of strings",
            field_name="hooks",
        )
    else:
        for index, item in enumerate(raw_hooks):
            path = f"hooks[{index}]"
            hook_name = item.get("name") if isinstance(item, Mapping) else item
            if not isinstance(hook_name, str) or not HOOK_NAME_RE.match(hook_name or ""):
                _diagnostic(
                    diagnostics, "PLUGIN_HOOK_NAME_INVALID",
                    f"{path} must be a string matching ^[a-z0-9][a-z0-9._-]{{0,63}}$",
                    field_name=path,
                )
                continue
            hooks.append(PluginHookDecl(name=hook_name))
        if hooks:
            _diagnostic(
                diagnostics, "PLUGIN_HOOKS_NOT_WIRED",
                "hooks are reserved and not wired in v1: no production fan-out "
                "passes tool_hooks (S3). Declaring them is legal; they will not run.",
                field_name="hooks",
                severity="warning",
            )

    # -- rpc_methods forbidden (S2/R3 import-time lock) -------------------------
    if "rpc_methods" in payload:
        _diagnostic(
            diagnostics, "PLUGIN_RPC_METHODS_FORBIDDEN",
            "v1 refuses plugin-declared RPC methods: the gateway method table is "
            "locked at import time (validate_classification, "
            "gateway/rpc/registry.py:600-649)",
            field_name="rpc_methods",
        )

    # -- entry required when there is anything to register ----------------------
    if (tools or commands) and not entry:
        _diagnostic(
            diagnostics, "PLUGIN_ENTRY_REQUIRED",
            "entry is required when tools or commands are declared",
            field_name="entry",
        )

    extra = {key: value for key, value in payload.items() if key not in _TOP_LEVEL_FIELDS}
    manifest = PluginManifest(
        schema_version=schema_version if isinstance(schema_version, int) else 0,
        id=manifest_id,
        name=name if isinstance(name, str) else "",
        version=version if isinstance(version, str) else "",
        entry=entry,
        description=description if isinstance(description, (str, Mapping)) else "",
        permissions=permissions,
        tools=tuple(tools),
        commands=tuple(commands),
        hooks=PluginHooksDecl(hooks=tuple(hooks)),
        extra=extra,
    )
    return manifest, diagnostics


def _payload_of(manifest: PluginManifest) -> dict[str, Any]:
    """Round-trip a manifest back to its JSON payload shape (loss-aware)."""

    out: dict[str, Any] = {
        "schema_version": manifest.schema_version,
        "id": manifest.id,
        "name": manifest.name,
    }
    if manifest.version:
        out["version"] = manifest.version
    if manifest.entry:
        out["entry"] = manifest.entry
    if manifest.description:
        out["description"] = (
            dict(manifest.description)
            if isinstance(manifest.description, Mapping)
            else manifest.description
        )
    perms: dict[str, Any] = {"requested": list(manifest.permissions.requested)}
    if manifest.permissions.granted:
        perms["granted"] = list(manifest.permissions.granted)
    perms.update(manifest.permissions.extra)
    if perms:
        out["permissions"] = perms
    if manifest.tools:
        out["tools"] = [
            {
                "name": tool.name,
                "description": tool.description,
                "sandbox_domain": tool.sandbox_domain,
                **({"parameters": dict(tool.parameters)} if tool.parameters else {}),
                **dict(tool.extra),
            }
            for tool in manifest.tools
        ]
    if manifest.commands:
        out["commands"] = [
            {
                "name": command.name,
                "execution": {
                    surface: {"kind": binding.kind, "rpc_method": binding.rpc_method}
                    for surface, binding in sorted(command.execution.items())
                },
                **({"usage": command.usage} if command.usage else {}),
                **dict(command.extra),
            }
            for command in manifest.commands
        ]
    if manifest.hooks.hooks:
        out["hooks"] = [hook.name for hook in manifest.hooks.hooks]
    out.update(manifest.extra)
    return out


def parse_manifest(payload: Mapping[str, Any]) -> PluginManifest:
    """Strict parse: raise :class:`PluginManifestError` on any error diagnostic."""

    manifest, diagnostics = validate_manifest(payload)
    errors = [item for item in diagnostics if item.severity == "error"]
    if errors:
        raise PluginManifestError("plugin manifest is invalid", errors)
    assert manifest is not None  # errors empty ⇒ validate_manifest returned one
    return manifest


def parse_manifest_strict(path_text: str) -> PluginManifest:
    """Read + strict-parse a plugin.json from a filesystem path (loader helper).

    Kept separate from :func:`parse_manifest` so pure-shape tests never touch
    the disk; SPEC-004's transaction is the intended caller.
    """

    from pathlib import Path  # local import: keep module import side-effect free

    raw = Path(path_text).read_text(encoding="utf-8")
    return parse_manifest(json.loads(raw))


def to_payload(manifest: PluginManifest) -> dict[str, Any]:
    """Public round-trip helper (SPEC-001 I3 parity: parse -> emit == input)."""

    return _payload_of(manifest)
