"""Architecture gates for the typed RPC Contract migration."""

from __future__ import annotations

import ast
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PACKAGE_ROOT = ROOT / "src" / "opensquilla"
GATEWAY_ROOT = PACKAGE_ROOT / "gateway"
CONTRACT_ROOT = PACKAGE_ROOT / "contracts"
GENERATED_CONTRACT_ROOT = CONTRACT_ROOT / "generated"
RPC_CONTEXT = GATEWAY_ROOT / "rpc" / "registry.py"
GENERATED_WIRE_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/contracts/adapters/sessions_list_contract.py",
        "src/opensquilla/gateway/adapters/sessions_list_contract.py",
        "src/opensquilla/contracts/adapters/sessions_resolve_contract.py",
        "src/opensquilla/gateway/adapters/sessions_resolve_contract.py",
        "src/opensquilla/contracts/adapters/sessions_search_contract.py",
        "src/opensquilla/gateway/adapters/sessions_search_contract.py",
        "src/opensquilla/contracts/adapters/sessions_changed_contract.py",
        "src/opensquilla/contracts/adapters/conversation_events.py",
        # Approval wire models terminate at the dormant UI boundary.
        "src/opensquilla/contracts/adapters/approval_center_contract.py",
        # S17 keeps the two migrated Goal operations behind GoalCenter; the
        # remaining Goal mutations stay on the legacy path.  S18 adds the
        # Gateway registration boundary without changing their implementation.
        "src/opensquilla/contracts/adapters/goals_contract.py",
        "src/opensquilla/gateway/adapters/goals_contract.py",
        "src/opensquilla/gateway/adapters/plans_contract.py",
        # Session read Contracts are consumed only by the Gateway registration
        # Adapter; Application Modules and handlers receive domain values.
        "src/opensquilla/gateway/adapters/session_read_contract.py",
        # Additive connection-local snapshot and consumption control Contracts.
        "src/opensquilla/gateway/adapters/connection_recovery_contract.py",
        # Read-only acceptance recovery validates frozen material without copying bodies.
        "src/opensquilla/gateway/adapters/turn_receipt_contract.py",
        # SandboxRuntime handlers stay legacy-compatible while generated
        # descriptors own registration metadata and success validation.
        "src/opensquilla/gateway/adapters/sandbox_runtime_contract.py",
        # Repeated generated descriptor mechanics terminate at one private
        # Gateway Adapter helper; domain registrars retain explicit ownership
        # of their method inventories and public signatures.
        "src/opensquilla/gateway/adapters/_generated_contract_bindings.py",
        # Scoped telemetry wire models terminate at the registration Adapter.
        "src/opensquilla/gateway/adapters/telemetry_contract.py",
    }
)
GENERATED_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/contracts/adapters/sessions_list_contract.py",
        "src/opensquilla/engine/commands.py",
        "src/opensquilla/gateway/app.py",
        "src/opensquilla/gateway/guest_rpc_policy.py",
        "src/opensquilla/gateway/scopes.py",
    }
)
SESSIONS_RESOLVE_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/contracts/adapters/sessions_resolve_contract.py",
        "src/opensquilla/gateway/scopes.py",
    }
)
SESSIONS_SEARCH_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/contracts/adapters/sessions_search_contract.py",
        "src/opensquilla/gateway/scopes.py",
    }
)
GOALS_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/contracts/adapters/goals_contract.py",
    }
)
GOAL_MUTATION_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/gateway/adapters/goals_contract.py",
    }
)
PLANS_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/gateway/adapters/plans_contract.py",
    }
)
SESSIONS_CHANGED_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/contracts/adapters/sessions_changed_contract.py",
    }
)
CONVERSATION_EVENTS_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/contracts/adapters/conversation_events.py",
    }
)
SESSIONS_CREATE_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/gateway/scopes.py",
    }
)
SESSIONS_RENAME_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/gateway/guest_rpc_policy.py",
        "src/opensquilla/gateway/scopes.py",
    }
)
SESSIONS_DELETE_METADATA_IMPORT_ALLOWLIST = frozenset(
    {
        "src/opensquilla/gateway/guest_rpc_policy.py",
        "src/opensquilla/gateway/scopes.py",
    }
)
SESSIONS_LIST_LITERAL_ALLOWLIST: Counter[str] = Counter(
    {
        # This is a transport concurrency policy registry.  WebSocket is an
        # explicitly frozen file in the first vertical slice, not a second
        # method implementation or payload schema.
        "src/opensquilla/gateway/websocket.py": 1,
    }
)
SESSIONS_LIST_GATEWAY_ADAPTER = PACKAGE_ROOT / "gateway" / "adapters" / "sessions_list_contract.py"
# The retired 20-method RPC surface is absent; exact inventory remains pinned
# so this does not authorize unrelated wire growth.
# Primary-provider transitions add resetRecommended and upsertAndActivate.
# Retire the five legacy memory raw-fallback and repair methods.
# Add metadata-only Skill candidates and the allow-use setting.
# Add the owner-authorized workspace source reference reader.
# Add session-owned managed process list, output preview and stop.
# Retire 19 generated MetaSkill methods and nine legacy workflow methods.
# Retire router learning status and training feedback (two generated methods).
# Retire the three advanced agent administration methods.
# Add video-generation model discovery without changing existing method names.
# Add the seven market.* catalog/install methods (SPEC-006); the gateway RPC
# loader registers them and delegates through the market seam provider.
RUNTIME_RPC_METHOD_BASELINE = 295
RUNTIME_RPC_METHOD_DIGEST = "29b0b13c082534442371c559806c483c45d16be045f132a304fc328a6512f9ca"
STATIC_RPC_DECORATOR_BASELINE = 70

# Physical lines in the sessions/runtime slice remain tracked for the final
# closure measurement below.  The temporary S2a cumulative growth budget was
# intentionally retired when the sessions.search slice completed: later
# slices are allowed to improve a shared compatibility handler, and carrying
# that historical ceiling forward would either block valid work or encourage
# arbitrary budget increases.  Z1 is the authoritative gate for net authored
# production LOC reduction after each complete domain migration.
AUTHORED_RUNTIME_FILES = (
    "opensquilla-webui/src/App.vue",
    "opensquilla-webui/src/composables/usage/useUsageData.ts",
    "opensquilla-webui/src/composables/useSessions.ts",
    "opensquilla-webui/src/main.ts",
    "opensquilla-webui/src/types/rpc.ts",
    "opensquilla-webui/src/views/OverviewView.vue",
    "opensquilla-webui/src/views/SessionsView.vue",
    "opensquilla-webui/src/views/UsageView.vue",
    "opensquilla-webui/src/adapters/gateway/sessionDirectoryV4.ts",
    "opensquilla-webui/src/adapters/gateway/sessionLifecycleV4.ts",
    "opensquilla-webui/src/modules/sessionDirectory.ts",
    "opensquilla-webui/src/modules/sessionLifecycle.ts",
    "opensquilla-webui/src/modules/sessionRunStatus.ts",
    "src/opensquilla/cli/gateway_client.py",
    "src/opensquilla/contracts/adapters/sessions_list_contract.py",
    "src/opensquilla/contracts/adapters/sessions_resolve_contract.py",
    "src/opensquilla/engine/commands.py",
    "src/opensquilla/gateway/adapters/sessions_list_contract.py",
    "src/opensquilla/gateway/adapters/sessions_resolve_contract.py",
    "src/opensquilla/gateway/app.py",
    "src/opensquilla/gateway/guest_rpc_policy.py",
    "src/opensquilla/gateway/rpc_sessions.py",
    "src/opensquilla/gateway/rpc_system.py",
    "src/opensquilla/gateway/scopes.py",
    "src/opensquilla/gateway_client.py",
    "src/opensquilla/application/session_directory.py",
    "src/opensquilla/session_key.py",
)
AUTHORED_RUNTIME_LOC_BASELINE = 26_507

F2_TRANSPORT_FOUNDATION_FILES = (
    "opensquilla-webui/src/adapters/gateway/privateHttpTransport.ts",
    "opensquilla-webui/src/adapters/gateway/privateTransports.ts",
    "src/opensquilla/gateway/adapters/contract_method.py",
)
F2_GATEWAY_COMPOSITION_ROOT = "opensquilla-webui/src/adapters/gateway/gatewayAdapters.ts"
# F2 adds three explicitly reviewed HTTP hardening slices on top of the
# initial 849-line foundation: 58 lines for body lifecycle ownership, 103
# lines for filename/method/body validation (less 9 lines from native brand
# tightening), 135 lines for cancellation-safe response-body ownership, and
# 3 lines for hostile request-option normalization and 3 lines for endpoint
# input normalization.
# Keep the Transport allowance explicit so later domain slices cannot hide
# authored growth behind this infrastructure exception.  The Gateway Adapter
# composition root is deliberately excluded: every completed domain slice
# adds typed imports, one Interface member, and one Adapter registration there,
# which is reviewed architecture rather than Transport-foundation growth.
# Its structure is governed separately below and by the WebUI architecture
# import gate.  The three stable Transport files totalled 1,125 physical lines
# on the reviewed #1525 baseline.
# Connection stability adds 69 reviewed lines at this private seam: one flow
# owner, consumed/gap hooks, staging/install control and validated orphan-read
# credit cleanup. The snapshot-install/recovery result contract adds three
# further reviewed lines. Domain recovery stays outside the generic transport
# seam.
F2_TRANSPORT_FOUNDATION_LOC_CEILING = 1_125 + 72

WEBUI_SOURCE_ROOT = ROOT / "opensquilla-webui" / "src"
WEBUI_LEGACY_TRANSPORT_IDENTIFIERS = (
    "supportsMethod",
    "supportsEvent",
    "waitForConnection",
    "markMethodUnavailable",
    "createLegacySessionConversation",
)

R3_APPLICATION_MODULE_FILES = (
    "src/opensquilla/application/app_settings.py",
    "src/opensquilla/application/provider_configuration.py",
    "src/opensquilla/application/sandbox_runtime.py",
    "src/opensquilla/application/session_read.py",
    "src/opensquilla/application/setup_workflow.py",
    "src/opensquilla/application/session_maintenance.py",
    "src/opensquilla/application/session_reset.py",
    "src/opensquilla/application/observability.py",
    "src/opensquilla/application/skill_catalog.py",
    "src/opensquilla/application/skill_management.py",
    "src/opensquilla/application/artifact_workbench.py",
)

# Generated schema artifacts and consumer tests are intentionally excluded:
# this ledger measures the five authored seams that carry SandboxRuntime's
# domain, wire projection, and registration complexity.  The large-PR plan
# requires a hard split before this surface exceeds 3,000 physical lines.
SANDBOX_RUNTIME_AUTHORED_FILES = (
    "opensquilla-webui/src/adapters/gateway/sandboxRuntimeV4.ts",
    "opensquilla-webui/src/modules/sandboxRuntime.ts",
    "src/opensquilla/application/sandbox_runtime.py",
    "src/opensquilla/gateway/adapters/sandbox_runtime.py",
    "src/opensquilla/gateway/adapters/sandbox_runtime_contract.py",
)
SANDBOX_RUNTIME_AUTHORED_LOC_CEILING = 3_000

# Each domain includes its current business bodies, concrete primitives and
# registrations, not just the thin Application/Adapter files. The explicit
# symbol inventory makes moving or deleting a mixed-module implementation an
# accounting change that must be reviewed together with its callers.
SESSION_DOMAIN_OWNERSHIP = json.loads(
    (ROOT / ".github/ci/session-domain-ownership.json").read_text(encoding="utf-8")
)

# SessionMaintenance owns two high-risk workflows (reset and manual
# compaction) behind one generated registration boundary.  The reset baseline
# added 830 authored lines that the old mixed ledger did not represent; this
# explicit five-file ledger covers both Applications and both Gateway
# Adapters. Generated schemas and fixtures stay excluded, and it uses the
# existing 3,000-line hard ceiling rather than widening it.
SESSION_MAINTENANCE_AUTHORED_FILES = (
    "src/opensquilla/application/session_reset.py",
    "src/opensquilla/gateway/adapters/session_reset.py",
    "src/opensquilla/application/session_maintenance.py",
    "src/opensquilla/gateway/adapters/session_maintenance.py",
    "src/opensquilla/gateway/adapters/session_maintenance_contract.py",
    "src/opensquilla/gateway/session_maintenance_runtime.py",
)
SESSION_MAINTENANCE_AUTHORED_LOC_CEILING = 3_000

RPC_IMPLEMENTATION_PREFIX = "opensquilla.gateway.rpc_"
RPC_LOADER = GATEWAY_ROOT / "rpc" / "__init__.py"


def _relative(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def _python_files(root: Path) -> list[Path]:
    return [path for path in sorted(root.rglob("*.py")) if "__pycache__" not in path.parts]


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _terminal_ast_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        return _terminal_ast_name(node.value)
    return ""


def _is_application_port_boundary(node: ast.ClassDef) -> bool:
    return node.name.endswith(("Port", "Ports")) or any(
        _terminal_ast_name(base).endswith("Port") for base in node.bases
    )


def _class_methods(node: ast.ClassDef) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    return [item for item in node.body if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _constructor_bindings(
    node: ast.ClassDef,
) -> tuple[set[str], set[str]]:
    """Return RpcContext attributes and injected callable/object attributes."""

    initializer = next(
        (method for method in _class_methods(node) if method.name == "__init__"),
        None,
    )
    if initializer is None:
        return set(), set()
    arguments = (
        *initializer.args.posonlyargs,
        *initializer.args.args,
        *initializer.args.kwonlyargs,
    )
    rpc_context_parameters = {
        argument.arg
        for argument in arguments
        if argument.annotation is not None and "RpcContext" in ast.unparse(argument.annotation)
    }
    constructor_parameters = {argument.arg for argument in arguments} - {"self"}
    rpc_context_attributes: set[str] = set()
    injected_attributes: set[str] = set()
    for assignment in ast.walk(initializer):
        if not isinstance(assignment, (ast.Assign, ast.AnnAssign)):
            continue
        value = assignment.value
        if not isinstance(value, ast.Name) or value.id not in constructor_parameters:
            continue
        targets = assignment.targets if isinstance(assignment, ast.Assign) else [assignment.target]
        for target in targets:
            if not (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
            ):
                continue
            if value.id in rpc_context_parameters:
                rpc_context_attributes.add(target.attr)
            else:
                injected_attributes.add(target.attr)
    return rpc_context_attributes, injected_attributes


def _contains_rpc_context_reference(node: ast.AST, attributes: set[str]) -> bool:
    return any(
        isinstance(item, ast.Attribute)
        and isinstance(item.value, ast.Name)
        and item.value.id == "self"
        and item.attr in attributes
        for item in ast.walk(node)
    )


def _semantic_parameters(method: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    """Return typed use-case inputs whose wire shape must not be reconstructed."""

    return {
        argument.arg
        for argument in (
            *method.args.posonlyargs,
            *method.args.args,
            *method.args.kwonlyargs,
        )
        if argument.arg
        in {
            "command",
            "identity",
            "query",
            "request",
            "target",
            "topic",
        }
    }


def _references_name(node: ast.AST, names: set[str]) -> bool:
    return any(isinstance(item, ast.Name) and item.id in names for item in ast.walk(node))


def _mapping_expression(
    node: ast.AST,
    bindings: set[str],
    semantic_parameters: set[str],
) -> bool:
    if isinstance(node, (ast.Dict, ast.DictComp)):
        return _references_name(node, semantic_parameters | bindings)
    if isinstance(node, ast.Name):
        return node.id in bindings
    if isinstance(node, ast.Attribute):
        return node.attr in {
            "attributes",
            "filters",
            "options",
            "params",
            "payload",
            "values",
        } and _references_name(node, semantic_parameters | bindings)
    if isinstance(node, ast.Call):
        name = _terminal_ast_name(node.func)
        return (name == "dict" or name.endswith(("_params", "_payload"))) and _references_name(
            node, semantic_parameters | bindings
        )
    if isinstance(node, ast.IfExp):
        return _mapping_expression(node.body, bindings, semantic_parameters) or _mapping_expression(
            node.orelse, bindings, semantic_parameters
        )
    return (
        isinstance(node, ast.BinOp)
        and isinstance(node.op, ast.BitOr)
        and (
            _mapping_expression(node.left, bindings, semantic_parameters)
            or _mapping_expression(node.right, bindings, semantic_parameters)
        )
    )


def _mapping_bindings(method: ast.FunctionDef | ast.AsyncFunctionDef) -> set[str]:
    bindings: set[str] = set()
    semantic_parameters = _semantic_parameters(method)
    changed = True
    while changed:
        changed = False
        for node in ast.walk(method):
            if isinstance(node, ast.Assign):
                value = node.value
                targets = node.targets
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                value = node.value
                targets = [node.target]
            else:
                continue
            if not _mapping_expression(value, bindings, semantic_parameters):
                continue
            for target in targets:
                if isinstance(target, ast.Name) and target.id not in bindings:
                    bindings.add(target.id)
                    changed = True
    return bindings


def _imported_modules(path: Path, node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if not isinstance(node, ast.ImportFrom):
        return []
    if node.level == 0:
        return [node.module] if node.module else []

    relative = path.relative_to(PACKAGE_ROOT).with_suffix("")
    module_parts = ["opensquilla", *relative.parts]
    if module_parts[-1] == "__init__":
        package_parts = module_parts[:-1]
    else:
        package_parts = module_parts[:-1]
    ascend = node.level - 1
    anchor = package_parts[: len(package_parts) - ascend]
    suffix = node.module.split(".") if node.module else []
    return [".".join([*anchor, *suffix])]


def test_contract_package_remains_a_leaf_module() -> None:
    violations: list[str] = []
    for path in _python_files(CONTRACT_ROOT):
        for node in ast.walk(_tree(path)):
            for module in _imported_modules(path, node):
                if module == "opensquilla" or (
                    module.startswith("opensquilla.")
                    and not module.startswith("opensquilla.contracts")
                ):
                    violations.append(f"{_relative(path)} imports {module}")
    assert violations == []


def _generated_python_wire_consumers() -> set[str]:
    consumers: set[str] = set()
    for path in _python_files(PACKAGE_ROOT):
        # Generated registries are allowed to compose other generated models.
        # The boundary enforced below is between generated code and authored
        # production code, not between files inside the generated package.
        if path.is_relative_to(GENERATED_CONTRACT_ROOT):
            continue
        for node in ast.walk(_tree(path)):
            modules = _imported_modules(path, node)
            if any(
                module.startswith("opensquilla.contracts.generated.")
                and not module.endswith("_metadata")
                for module in modules
            ):
                consumers.add(_relative(path))

    return consumers


def test_generated_python_wire_types_are_adapter_only() -> None:
    consumers = _generated_python_wire_consumers()

    assert consumers == GENERATED_WIRE_IMPORT_ALLOWLIST


def test_generated_registry_stays_inside_the_generated_boundary() -> None:
    registry = GENERATED_CONTRACT_ROOT / "v4" / "gateway_contract_registry.py"
    imported_modules = {
        module for node in ast.walk(_tree(registry)) for module in _imported_modules(registry, node)
    }

    assert any(
        module.startswith("opensquilla.contracts.generated.v4.") for module in imported_modules
    )
    assert _relative(registry) not in _generated_python_wire_consumers()


def test_schema_derived_method_metadata_consumers_are_exact() -> None:
    allowlists = {
        "sessions.list": (
            "opensquilla.contracts.generated.v4.sessions_list_metadata",
            GENERATED_METADATA_IMPORT_ALLOWLIST,
        ),
        "sessions.resolve": (
            "opensquilla.contracts.generated.v4.sessions_resolve_metadata",
            SESSIONS_RESOLVE_METADATA_IMPORT_ALLOWLIST,
        ),
        "sessions.search": (
            "opensquilla.contracts.generated.v4.sessions_search_metadata",
            SESSIONS_SEARCH_METADATA_IMPORT_ALLOWLIST,
        ),
        "sessions.changed": (
            "opensquilla.contracts.generated.v4.sessions_changed_metadata",
            SESSIONS_CHANGED_METADATA_IMPORT_ALLOWLIST,
        ),
        "conversation.events": (
            "opensquilla.contracts.generated.v4.conversation_events_metadata",
            CONVERSATION_EVENTS_METADATA_IMPORT_ALLOWLIST,
        ),
        "sessions.create": (
            "opensquilla.contracts.generated.v4.sessions_create_metadata",
            SESSIONS_CREATE_METADATA_IMPORT_ALLOWLIST,
        ),
        "sessions.rename": (
            "opensquilla.contracts.generated.v4.sessions_rename_metadata",
            SESSIONS_RENAME_METADATA_IMPORT_ALLOWLIST,
        ),
        "sessions.delete": (
            "opensquilla.contracts.generated.v4.sessions_delete_metadata",
            SESSIONS_DELETE_METADATA_IMPORT_ALLOWLIST,
        ),
        "goals.status": (
            "opensquilla.contracts.generated.v4.goals_status_metadata",
            GOALS_METADATA_IMPORT_ALLOWLIST,
        ),
        "goals.set": (
            "opensquilla.contracts.generated.v4.goals_set_metadata",
            GOALS_METADATA_IMPORT_ALLOWLIST,
        ),
        "goals.capabilities": (
            "opensquilla.contracts.generated.v4.goals_capabilities_metadata",
            GOALS_METADATA_IMPORT_ALLOWLIST,
        ),
        "goals.reattach": (
            "opensquilla.contracts.generated.v4.goals_reattach_metadata",
            GOALS_METADATA_IMPORT_ALLOWLIST,
        ),
        "goals.edit": (
            "opensquilla.contracts.generated.v4.goals_edit_metadata",
            GOAL_MUTATION_METADATA_IMPORT_ALLOWLIST,
        ),
        "goals.pause": (
            "opensquilla.contracts.generated.v4.goals_pause_metadata",
            GOAL_MUTATION_METADATA_IMPORT_ALLOWLIST,
        ),
        "goals.resume": (
            "opensquilla.contracts.generated.v4.goals_resume_metadata",
            GOAL_MUTATION_METADATA_IMPORT_ALLOWLIST,
        ),
        "goals.clear": (
            "opensquilla.contracts.generated.v4.goals_clear_metadata",
            GOAL_MUTATION_METADATA_IMPORT_ALLOWLIST,
        ),
        "plans.setMode": (
            "opensquilla.contracts.generated.v4.plans_set_mode_metadata",
            PLANS_METADATA_IMPORT_ALLOWLIST,
        ),
        "plans.revise": (
            "opensquilla.contracts.generated.v4.plans_revise_metadata",
            PLANS_METADATA_IMPORT_ALLOWLIST,
        ),
        "plans.implement": (
            "opensquilla.contracts.generated.v4.plans_implement_metadata",
            PLANS_METADATA_IMPORT_ALLOWLIST,
        ),
        "plans.cancelRun": (
            "opensquilla.contracts.generated.v4.plans_cancel_run_metadata",
            PLANS_METADATA_IMPORT_ALLOWLIST,
        ),
    }
    # Index all metadata consumers in one source-tree scan instead of parsing
    # the entire package again for every method's allowlist.
    consumers_by_module: dict[str, set[str]] = {
        module_name: set() for module_name, _ in allowlists.values()
    }
    for path in _python_files(PACKAGE_ROOT):
        for node in ast.walk(_tree(path)):
            for module_name in _imported_modules(path, node):
                if module_name in consumers_by_module:
                    consumers_by_module[module_name].add(_relative(path))

    for method, (module_name, allowlist) in allowlists.items():
        consumers = consumers_by_module[module_name]
        unexpected = consumers - allowlist
        stale = allowlist - consumers
        assert unexpected == set(), f"unexpected {method} metadata imports: {unexpected}"
        assert stale == set(), f"stale {method} metadata import allowlist: {stale}"


def test_sessions_list_authored_literal_debt_is_exact() -> None:
    actual: Counter[str] = Counter()
    for path in _python_files(PACKAGE_ROOT):
        if path.is_relative_to(GENERATED_CONTRACT_ROOT):
            continue
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.Constant) and node.value == "sessions.list":
                actual[_relative(path)] += 1

    unexpected = actual - SESSIONS_LIST_LITERAL_ALLOWLIST
    stale = SESSIONS_LIST_LITERAL_ALLOWLIST - actual
    assert unexpected == Counter(), f"unexpected sessions.list literals: {unexpected}"
    assert stale == Counter(), f"stale sessions.list literal allowlist: {stale}"


def _module_name(path: Path) -> str:
    relative = path.relative_to(PACKAGE_ROOT).with_suffix("")
    parts = list(relative.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(["opensquilla", *parts])


def _module_import_graph() -> dict[str, set[str]]:
    paths = _python_files(PACKAGE_ROOT)
    known = {_module_name(path) for path in paths}
    graph: dict[str, set[str]] = {name: set() for name in known}
    for path in paths:
        source = _module_name(path)
        for node in ast.walk(_tree(path)):
            for target in _imported_modules(path, node):
                if target in known:
                    graph[source].add(target)
    return graph


def _reaches(graph: dict[str, set[str]], start: str, target: str) -> bool:
    pending = [start]
    seen: set[str] = set()
    while pending:
        current = pending.pop()
        if current == target:
            return True
        if current in seen:
            continue
        seen.add(current)
        pending.extend(graph.get(current, ()))
    return False


def test_contract_gateway_adapters_do_not_join_a_gateway_cycle() -> None:
    graph = _module_import_graph()
    resolve_adapter = PACKAGE_ROOT / "gateway" / "adapters" / "sessions_resolve_contract.py"
    goals_adapter = PACKAGE_ROOT / "gateway" / "adapters" / "goals_contract.py"
    sandbox_adapter = PACKAGE_ROOT / "gateway" / "adapters" / "sandbox_runtime_contract.py"
    generated_binding_helper = (
        PACKAGE_ROOT / "gateway" / "adapters" / "_generated_contract_bindings.py"
    )
    lifecycle_adapter = PACKAGE_ROOT / "gateway" / "adapters" / "session_lifecycle_contract.py"
    expected_gateway_dependencies = {
        SESSIONS_LIST_GATEWAY_ADAPTER: ["opensquilla.gateway.adapters.contract_method"],
        resolve_adapter: ["opensquilla.gateway.adapters.contract_method"],
        goals_adapter: ["opensquilla.gateway.adapters.contract_method"],
        sandbox_adapter: ["opensquilla.gateway.adapters.contract_method"],
        generated_binding_helper: ["opensquilla.gateway.adapters.contract_method"],
        lifecycle_adapter: [
            "opensquilla.gateway.adapters._generated_contract_bindings",
            "opensquilla.gateway.adapters.contract_method",
        ],
    }
    for adapter_path, expected_dependencies in expected_gateway_dependencies.items():
        adapter = _module_name(adapter_path)
        cycle_edges = sorted(
            dependency for dependency in graph[adapter] if _reaches(graph, dependency, adapter)
        )
        gateway_dependencies = sorted(
            dependency
            for dependency in graph[adapter]
            if dependency.startswith("opensquilla.gateway")
        )
        assert gateway_dependencies == expected_dependencies, (
            f"{adapter} has unexpected Gateway dependencies: {gateway_dependencies}"
        )
        assert cycle_edges == [], f"{adapter} joined a Python import cycle: {cycle_edges}"


def test_sandbox_application_module_is_transport_neutral_and_typed() -> None:
    module_path = PACKAGE_ROOT / "application" / "sandbox_runtime.py"
    tree = _tree(module_path)
    forbidden_import_prefixes = (
        "opensquilla.contracts.generated",
        "opensquilla.gateway",
        "opensquilla.runtime_packs",
        "opensquilla.sandbox",
    )
    forbidden_typing_names = {"Any", "Mapping", "MutableMapping"}
    wire_field_names = {
        "autonomousPaused",
        "componentId",
        "operationId",
        "policyVersion",
        "requiresAdmin",
        "runMode",
        "schemaVersion",
        "sessionKey",
    }

    imported_modules: set[str] = set()
    imported_typing_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported_modules.add(node.module)
            if node.module == "typing":
                imported_typing_names.update(alias.name for alias in node.names)

    forbidden_imports = sorted(
        module for module in imported_modules if module.startswith(forbidden_import_prefixes)
    )
    leaked_wire_fields = sorted(
        {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value in wire_field_names
        }
    )
    payload_projectors = sorted(
        {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and node.attr == "to_payload"
        }
    )
    production_fakes = sorted(
        node.name
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name.startswith("InMemory")
    )

    assert forbidden_imports == [], (
        f"sandbox application imports infrastructure: {forbidden_imports}"
    )
    assert imported_typing_names.isdisjoint(forbidden_typing_names), (
        "sandbox application must expose typed DTOs instead of generic JSON bags: "
        f"{sorted(imported_typing_names & forbidden_typing_names)}"
    )
    assert leaked_wire_fields == [], (
        f"sandbox application owns wire field names: {leaked_wire_fields}"
    )
    assert payload_projectors == [], "sandbox application must not project transport payloads"
    assert production_fakes == [], f"test fakes leaked into production: {production_fakes}"


def test_sandbox_runtime_authored_surface_stays_within_large_pr_ceiling() -> None:
    current = _physical_lines(SANDBOX_RUNTIME_AUTHORED_FILES)
    assert current <= SANDBOX_RUNTIME_AUTHORED_LOC_CEILING, (
        f"SandboxRuntime authored seams total {current} lines; split the domain at its "
        f"predefined Module/Port or consumer boundary before exceeding "
        f"{SANDBOX_RUNTIME_AUTHORED_LOC_CEILING}"
    )


def test_session_lifecycle_application_module_is_transport_neutral_and_typed() -> None:
    module_path = PACKAGE_ROOT / "application" / "session_lifecycle.py"
    tree = _tree(module_path)
    forbidden_import_prefixes = (
        "opensquilla.contracts.generated",
        "opensquilla.gateway",
    )
    forbidden_typing_names = {"Any", "Mapping", "MutableMapping"}
    wire_field_names = {
        "agentId",
        "authProfile",
        "beforeMessageId",
        "displayName",
        "forkMode",
        "parentKey",
        "providerOverride",
        "seededMessage",
        "sessionId",
        "throughTurnId",
        "workspaceId",
    }

    imported_modules: set[str] = set()
    imported_typing_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported_modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                imported_modules.add(node.module)
            if node.module == "typing":
                imported_typing_names.update(alias.name for alias in node.names)

    forbidden_imports = sorted(
        module for module in imported_modules if module.startswith(forbidden_import_prefixes)
    )
    leaked_wire_fields = sorted(
        {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value in wire_field_names
        }
    )
    payload_projectors = sorted(
        {
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and node.attr == "to_payload"
        }
    )
    production_fakes = sorted(
        node.name
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name.startswith("InMemory")
    )

    assert forbidden_imports == [], (
        f"SessionLifecycle application imports infrastructure: {forbidden_imports}"
    )
    assert imported_typing_names.isdisjoint(forbidden_typing_names), (
        "SessionLifecycle application must expose typed DTOs instead of JSON bags: "
        f"{sorted(imported_typing_names & forbidden_typing_names)}"
    )
    assert leaked_wire_fields == [], (
        f"SessionLifecycle application owns wire field names: {leaked_wire_fields}"
    )
    assert payload_projectors == [], (
        "SessionLifecycle application must not project transport payloads"
    )
    assert production_fakes == [], f"test fakes leaked into production: {production_fakes}"


def _session_domain_authored_ledger(domain: str) -> dict[str, int]:
    spec = SESSION_DOMAIN_OWNERSHIP["domains"][domain]
    ledger = {
        path: _physical_lines((path,)) for path in spec["whole_files"]
    }
    assert not (set(spec["whole_files"]) & set(spec["owned_symbols"]))
    borrowed = {
        (entry["path"], entry["symbol"])
        for entry in SESSION_DOMAIN_OWNERSHIP["cross_domain_boundaries"]
        if entry["owner"] != domain
    }
    registrars = set(spec["registrars"])
    for path, names in spec["owned_symbols"].items():
        tree = _tree(ROOT / path)
        definitions = {
            node.name: node for node in tree.body
            if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
        }
        missing = set(names) - definitions.keys()
        assert not missing, (
            f"{domain}: relocated/deleted bodies need an ownership review: {missing}"
        )
        for name in names:
            node = definitions[name]
            local_dependencies = {
                child.id for child in ast.walk(node) if isinstance(child, ast.Name)
            } & definitions.keys()
            unaccounted = {
                dependency for dependency in local_dependencies
                if dependency not in names and (path, dependency) not in borrowed
            }
            assert not unaccounted, f"{domain}: uncounted primitives in {path}: {unaccounted}"
            start = min([node.lineno, *(item.lineno for item in node.decorator_list)])
            assert node.end_lineno is not None
            ledger[f"{path}:{name}"] = node.end_lineno - start + 1
        for node in tree.body:
            if isinstance(node, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            if any(
                isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
                and child.func.id in registrars for child in ast.walk(node)
            ):
                assert node.end_lineno is not None
                ledger[f"{path}:registration@{node.lineno}"] = node.end_lineno - node.lineno + 1
    return ledger


def test_session_domain_ownership_covers_each_borrowed_implementation() -> None:
    manifest = SESSION_DOMAIN_OWNERSHIP
    assert manifest["line_budget_policy"] == "accounting-only"
    assert set(manifest["domains"]) == {"SessionLifecycle", "TurnAdmission", "PendingInputQueue"}
    for entry in manifest["cross_domain_boundaries"]:
        owner = manifest["domains"][entry["owner"]]
        assert entry["symbol"] in owner["owned_symbols"][entry["path"]]
    for domain in manifest["domains"]:
        assert _session_domain_authored_ledger(domain)


def _assert_session_domain_accounting(domain: str) -> None:
    spec = SESSION_DOMAIN_OWNERSHIP["domains"][domain]
    whole_files = spec["whole_files"]
    assert len(whole_files) == len(set(whole_files)), f"{domain}: duplicate whole-file ownership"
    declared_units = set(whole_files)
    for path, names in spec["owned_symbols"].items():
        assert len(names) == len(set(names)), f"{domain}: duplicate symbol ownership in {path}"
        declared_units.update(f"{path}:{name}" for name in names)
    ledger = _session_domain_authored_ledger(domain)
    assert declared_units <= ledger.keys(), f"{domain}: declared production units were omitted"
    assert ledger and all(lines > 0 for lines in ledger.values()), (
        f"{domain}: missing or empty production units must not silently leave the ledger"
    )


def test_session_lifecycle_authored_surface_has_complete_accounting() -> None:
    _assert_session_domain_accounting("SessionLifecycle")


def test_turn_admission_authored_surface_has_complete_accounting() -> None:
    _assert_session_domain_accounting("TurnAdmission")


def test_pending_input_queue_authored_surface_has_complete_accounting() -> None:
    _assert_session_domain_accounting("PendingInputQueue")


def test_session_maintenance_authored_surface_stays_within_large_pr_ceiling() -> None:
    current = _physical_lines(SESSION_MAINTENANCE_AUTHORED_FILES)
    assert current <= SESSION_MAINTENANCE_AUTHORED_LOC_CEILING, (
        f"SessionMaintenance authored seams total {current} lines; split reset and "
        f"manual compaction before exceeding {SESSION_MAINTENANCE_AUTHORED_LOC_CEILING}"
    )


def test_conversation_ancillary_application_does_not_depend_on_gateway() -> None:
    path = PACKAGE_ROOT / "application" / "conversation_ancillary.py"
    tree = _tree(path)
    forbidden_imports: list[str] = []
    imported_names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.startswith("opensquilla.gateway"):
                forbidden_imports.append(module)
            imported_names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("opensquilla.gateway"):
                    forbidden_imports.append(alias.name)

    assert forbidden_imports == []
    assert "RpcContext" not in imported_names


def test_agent_catalog_application_does_not_depend_on_gateway() -> None:
    path = PACKAGE_ROOT / "application" / "agent_catalog.py"
    tree = _tree(path)
    forbidden_imports: list[str] = []
    imported_names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.startswith("opensquilla.gateway"):
                forbidden_imports.append(module)
            imported_names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("opensquilla.gateway"):
                    forbidden_imports.append(alias.name)

    assert forbidden_imports == []
    assert "RpcContext" not in imported_names


def test_channel_administration_application_does_not_depend_on_gateway() -> None:
    path = PACKAGE_ROOT / "application" / "channel_administration.py"
    tree = _tree(path)
    forbidden_imports: list[str] = []
    imported_names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.startswith("opensquilla.gateway"):
                forbidden_imports.append(module)
            imported_names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("opensquilla.gateway"):
                    forbidden_imports.append(alias.name)

    assert forbidden_imports == []
    assert "RpcContext" not in imported_names


def test_cron_scheduler_application_does_not_depend_on_gateway() -> None:
    path = PACKAGE_ROOT / "application" / "cron_scheduler.py"
    tree = _tree(path)
    forbidden_imports: list[str] = []
    imported_names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.startswith("opensquilla.gateway"):
                forbidden_imports.append(module)
            imported_names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith("opensquilla.gateway"):
                    forbidden_imports.append(alias.name)

    assert forbidden_imports == []
    assert "RpcContext" not in imported_names


def test_r5_gateway_adapters_depend_on_typed_ports_not_rpc_callbacks() -> None:
    adapter_paths = (
        PACKAGE_ROOT / "gateway" / "adapters" / "channel_administration.py",
        PACKAGE_ROOT / "gateway" / "adapters" / "cron_scheduler.py",
        PACKAGE_ROOT / "gateway" / "adapters" / "observability.py",
        PACKAGE_ROOT / "gateway" / "adapters" / "skill_catalog.py",
        PACKAGE_ROOT / "gateway" / "adapters" / "skill_management.py",
    )
    forbidden_names = {
        "GatewayChannelAdministrationCallbacks",
        "GatewayCronCallbacks",
        "GatewayLogReaderPort",
        "GatewayReadinessDataPort",
        "GatewayReadinessEvaluationPort",
        "GatewaySkillCatalogReadPort",
        "GatewaySkillManagementPort",
    }
    violations: list[str] = []

    for path in adapter_paths:
        tree = _tree(path)
        relative = path.relative_to(ROOT).as_posix()
        for node in ast.walk(tree):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name in forbidden_names:
                    violations.append(f"{relative}:{node.lineno}: defines {node.name}")
            elif isinstance(node, ast.Name) and node.id == "Callable":
                violations.append(f"{relative}:{node.lineno}: references Callable")
            elif (
                isinstance(node, ast.Name)
                and node.id == "RpcContext"
                and path.name != "observability.py"
            ):
                violations.append(f"{relative}:{node.lineno}: references RpcContext")
            elif isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    forbidden_imports = forbidden_names | {"Callable"}
                    if path.name != "observability.py":
                        forbidden_imports.add("RpcContext")
                    if alias.name in forbidden_imports:
                        violations.append(f"{relative}:{node.lineno}: imports {alias.name}")

    assert violations == [], "R5 Gateway callback seams returned:\n" + "\n".join(violations)


def test_observability_readiness_ports_return_typed_findings() -> None:
    path = PACKAGE_ROOT / "application" / "observability.py"
    tree = _tree(path)
    data_port = next(
        node
        for node in tree.body
        if isinstance(node, ast.ClassDef) and node.name == "ReadinessDataPort"
    )
    methods = [
        node
        for node in data_port.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]

    assert methods
    assert {
        ast.unparse(method.returns) if method.returns is not None else ""
        for method in methods
    } == {"Sequence[ReadinessFinding]"}
    assert not any(
        isinstance(node, ast.ImportFrom)
        and node.module == "typing"
        and any(alias.name == "Any" for alias in node.names)
        for node in ast.walk(tree)
    )


def test_r5_rpc_factories_bind_concrete_typed_runtime_ports() -> None:
    expected_bindings = {
        "rpc_channels.py": (
            "_ChannelAdministrationRuntime(ctx)",
            "_ChannelPairingRuntime(ctx)",
        ),
        "rpc_cron.py": (
            "_CronSchedulerRuntime(ctx)",
            "_CronSubscriptionRuntime(ctx)",
        ),
        "rpc_doctor.py": ("_GatewayReadinessRuntime(ctx)",),
        "rpc_logs.py": ("_GatewayLogReaderRuntime(ctx)",),
        "rpc_skills.py": (
            "_SkillCatalogRuntime(ctx)",
            "_SkillManagementRuntime(ctx)",
        ),
    }

    for filename, bindings in expected_bindings.items():
        source = (PACKAGE_ROOT / "gateway" / filename).read_text(encoding="utf-8")
        for binding in bindings:
            assert binding in source, f"{filename} must bind {binding}"


def test_rpc_context_does_not_grow_past_pinned_main() -> None:
    tree = _tree(RPC_CONTEXT)
    context = next(
        node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "RpcContext"
    )
    fields = [node for node in context.body if isinstance(node, ast.AnnAssign)]
    assert len(fields) <= 33


def _physical_lines(relative_paths: tuple[str, ...]) -> int:
    return sum(
        len((ROOT / relative).read_text(encoding="utf-8").splitlines())
        for relative in relative_paths
        if (ROOT / relative).is_file()
    )


def test_z1_authored_runtime_is_smaller_than_platform_baseline() -> None:
    current = _physical_lines(AUTHORED_RUNTIME_FILES)
    assert current < AUTHORED_RUNTIME_LOC_BASELINE, (
        f"Z1 authored runtime is {current} lines; complete domain migration must remain below "
        f"the reviewed #1525 baseline of {AUTHORED_RUNTIME_LOC_BASELINE}"
    )


def test_z1_webui_legacy_transport_surface_is_closed() -> None:
    legacy_rpc_types = WEBUI_SOURCE_ROOT / "types" / "rpc.ts"
    assert not legacy_rpc_types.exists(), (
        "types/rpc.ts must be deleted after domain ownership closes"
    )

    forbidden_identifiers: dict[str, list[str]] = {}
    raw_store_imports: list[str] = []
    for path in sorted(WEBUI_SOURCE_ROOT.rglob("*")):
        if not path.is_file() or path.suffix not in {".ts", ".tsx", ".js", ".jsx", ".vue"}:
            continue
        relative = path.relative_to(WEBUI_SOURCE_ROOT).as_posix()
        if ".test." in path.name or ".spec." in path.name:
            continue
        if relative.startswith("contracts/generated/"):
            continue
        source = path.read_text(encoding="utf-8")
        leaked = [name for name in WEBUI_LEGACY_TRANSPORT_IDENTIFIERS if name in source]
        if leaked:
            forbidden_identifiers[relative] = leaked
        if (
            "@/stores/rpc" in source or "./stores/rpc" in source or "../stores/rpc" in source
        ) and relative not in {"main.ts", "stores/rpc.ts"}:
            raw_store_imports.append(relative)

    assert forbidden_identifiers == {}, (
        "legacy generic transport capabilities must stay deleted from production WebUI: "
        f"{forbidden_identifiers}"
    )
    assert raw_store_imports == [], (
        "useRpcStore is private to the composition root and transport implementation: "
        f"{raw_store_imports}"
    )


def test_f2_transport_foundation_stays_within_explicit_ceiling() -> None:
    current = _physical_lines(F2_TRANSPORT_FOUNDATION_FILES)
    assert current <= F2_TRANSPORT_FOUNDATION_LOC_CEILING, (
        f"F2 authored Transport foundation grew to {current} lines; "
        f"the reviewed ceiling is {F2_TRANSPORT_FOUNDATION_LOC_CEILING}"
    )


def test_f2_gateway_composition_root_stays_declarative() -> None:
    source = (ROOT / F2_GATEWAY_COMPOSITION_ROOT).read_text(encoding="utf-8")
    forbidden = {
        "rpc.call(": "raw RPC calls",
        "rpc.request(": "raw RPC requests",
        "fetch(": "direct HTTP requests",
        "supportsMethod(": "wire capability checks",
        "supportsEvent(": "wire event capability checks",
        "waitForConnection(": "connection lifecycle ownership",
        "markMethodUnavailable(": "wire compatibility state",
    }
    leaked = [label for token, label in forbidden.items() if token in source]
    assert leaked == [], (
        "Gateway Adapter composition root must remain declarative; found " + ", ".join(leaked)
    )


def _method_registration_sites() -> list[tuple[str, str, str]]:
    sites: list[tuple[str, str, str]] = []
    for path in _python_files(GATEWAY_ROOT):
        for node in ast.walk(_tree(path)):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for decorator in node.decorator_list:
                if not (
                    isinstance(decorator, ast.Call)
                    and isinstance(decorator.func, ast.Attribute)
                    and decorator.func.attr == "method"
                    and decorator.args
                ):
                    continue
                argument = decorator.args[0]
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    method = argument.value
                elif isinstance(argument, ast.Name):
                    method = argument.id
                else:
                    method = ast.unparse(argument)
                sites.append((_relative(path), node.name, method))
    return sites


def test_static_rpc_decorator_sites_are_exact_and_contract_methods_are_adapter_registered() -> None:
    sites = _method_registration_sites()
    assert len(sites) == STATIC_RPC_DECORATOR_BASELINE
    assert [site for site in sites if site[2] in {"sessions.list", "SESSIONS_LIST_METHOD"}] == []
    assert [
        site for site in sites if site[2] in {"sessions.resolve", "SESSIONS_RESOLVE_METHOD"}
    ] == []
    assert [
        site
        for site in sites
        if site[2]
        in {
            "sessions.create",
            "sessions.fork",
            "sessions.forkThroughTurn",
            "sessions.rename",
            "sessions.delete",
            "sessions.reset",
            "sessions.contextCompact",
            "chat.send",
            "chat.abort",
            "sessions.send",
            "sessions.abort",
            "sessions.steer.v2",
            "sessions.pending_inputs.enqueue",
            "sessions.pending_inputs.list",
            "sessions.pending_inputs.update",
            "sessions.pending_inputs.reorder",
            "sessions.pending_inputs.cancel",
            "sessions.pending_inputs.dispatch",
            "sessions.pending_inputs.steer",
            "usage.status",
            "usage.query",
            "usage.cost",
            "commands.list_for_surface",
            "sessions.promptCacheKeepalive.status",
            "sessions.promptCacheKeepalive.set",
            "chat.clarify_submit",
            "agents.list",
            "channels.status",
            "channels.get",
            "channels.probe",
            "channels.logout",
            "channels.restart",
            "channels.pairings",
            "channels.pairing.approve",
            "channels.admin.set",
            "channels.pairing.revoke",
            "cron.list",
            "cron.status",
            "cron.create",
            "cron.update",
            "cron.remove",
            "cron.run",
            "cron.runs",
            "cron.subscribe",
            "cron.unsubscribe",
            "status",
            "doctor.status",
            "logs.status",
            "logs.tail",
            "telemetry.consent.set",
            "telemetry.client_launch.record",
            "telemetry.product_active.record",
            "plugin.approval.status",
            "plugin.approval.resolve",
            "plugin.approval.extend",
            "memory.import.info",
            "memory.import.start",
            "memory.import.status",
            "memory.import.retry",
            "memory.import.cancel",
            "memory.import.apply",
            "memory.import.undo",
            "memory.import.discard",
            "onboarding.channel.probe",
            "onboarding.channel.upsert",
            "onboarding.channel.remove",
            "onboarding.channel.enable",
            "onboarding.channel.disable",
            "plans.capabilities",
            "sandbox.path.list",
            "sandbox.path.create-directory",
            "sandbox.path.pick",
            "workspaces.open",
            "workspaces.update",
            "workspaces.pin",
            "workspaces.remove",
            "workspaces.history.delete",
            "migration.sources.list",
            "migration.sources.preview",
        }
    ] == []
    assert [
        site
        for site in sites
        if site[2]
        in {
            "goals.status",
            "goals.set",
            "goals.capabilities",
            "goals.reattach",
            "goals.edit",
            "goals.pause",
            "goals.resume",
            "goals.clear",
            "GOALS_STATUS_METHOD",
            "GOALS_SET_METHOD",
            "GOALS_CAPABILITIES_METHOD",
            "GOALS_REATTACH_METHOD",
            "GOALS_EDIT_METHOD",
            "GOALS_PAUSE_METHOD",
            "GOALS_RESUME_METHOD",
            "GOALS_CLEAR_METHOD",
        }
    ] == []
    assert [
        site
        for site in sites
        if site[2]
        in {
            "chat.history",
            "sessions.messages.subscribe",
            "sessions.messages.hydrate",
            "sessions.messages.snapshot",
            "sessions.messages.unsubscribe",
            "sessions.preview",
        }
    ] == []
    assert [
        site
        for site in sites
        if site[2]
        in {
            "sandbox.setup.status",
            "sandbox.setup.ensure",
            "sandbox.capability.status",
            "sandbox.policy.get",
            "sandbox.policy.defaults",
            "sandbox.policy.update",
            "sandbox.run_mode.preference.get",
            "sandbox.run_mode.preference.set",
            "sandbox.runtime.status",
            "sandbox.runtime.install",
            "sandbox.runtime.cancel",
            "sandbox.runtime.remove",
            "sandbox.runtime.discard_download",
            "sandbox.resume",
        }
    ] == []
    from opensquilla.gateway.adapters.artifact_workbench_contract import (
        ARTIFACT_WORKBENCH_CONTRACT_METHODS,
    )

    assert [site for site in sites if site[2] in ARTIFACT_WORKBENCH_CONTRACT_METHODS] == []


def test_artifact_workbench_has_no_callback_transition_path() -> None:
    paths = (
        ROOT / "src/opensquilla/gateway/adapters/artifact_workbench.py",
        ROOT / "src/opensquilla/gateway/rpc_artifacts.py",
        ROOT / "src/opensquilla/gateway/rpc_artifact_editing.py",
        ROOT / "src/opensquilla/gateway/rpc_workbench_resources.py",
        ROOT / "src/opensquilla/gateway/workbench_resource_runtime.py",
    )
    source = "\n".join(path.read_text(encoding="utf-8") for path in paths)
    assert "class _CallbackPort" not in source
    assert "del request" not in source
    assert "async def _execute_" not in source


def test_runtime_rpc_surface_is_exact_and_contract_methods_use_generic_adapter() -> None:
    from opensquilla.contracts.generated.v4.sessions_list_metadata import (
        SESSIONS_LIST_METHOD,
        SESSIONS_LIST_SCOPE,
    )
    from opensquilla.gateway.rpc import get_dispatcher

    registry = get_dispatcher()
    methods = registry.list_methods()
    terminal_methods = {
        "terminal.create", "terminal.write", "terminal.resize", "terminal.close",
        "terminal.consume",
    }
    sidechat_methods = {"sessions.sidechat.create", "sessions.sidechat.close"}
    workspace_methods = {"workspaces.create"}
    recommendation_methods = {
        "models.recommendations.get", "models.recommendations.apply",
        "models.recommendations.acknowledge",
    }
    market_methods = {
        "market.install", "market.uninstall", "market.outdated",
        "market.index.build", "market.search", "market.info", "market.sources",
    }
    assert terminal_methods.issubset(methods)
    assert sidechat_methods.issubset(methods)
    assert workspace_methods.issubset(methods)
    assert recommendation_methods.issubset(methods)
    assert market_methods.issubset(methods)
    consume_entry = registry.get_entry("terminal.consume")
    assert consume_entry is not None
    assert consume_entry.required_scope == "operator.write"
    assert len(methods) == RUNTIME_RPC_METHOD_BASELINE
    assert len(methods) == len(set(methods))
    # The terminal, sidechat, workspace and recommendation methods add to the frozen
    # legacy inventory. Keep the historical digest meaningful while pinning
    # new methods explicitly above.
    legacy_methods = (
        set(methods) - terminal_methods - sidechat_methods - workspace_methods
        - recommendation_methods - market_methods
    )
    digest = hashlib.sha256(("\n".join(sorted(legacy_methods)) + "\n").encode()).hexdigest()
    assert digest == RUNTIME_RPC_METHOD_DIGEST

    for method, scope in (
        ("workspaces.create", "operator.write"),
        ("sessions.messages.search", "operator.read"),
        ("sessions.processes.list", "operator.read"),
        ("sessions.processes.log", "operator.read"),
        ("sessions.processes.stop", "operator.write"),
        ("turns.receipt.get", "operator.read"),
        ("sessions.sidechat.create", "operator.write"),
        ("sessions.sidechat.close", "operator.write"),
        ("models.recommendations.get", "operator.read"),
        ("models.recommendations.apply", "operator.admin"),
        ("models.recommendations.acknowledge", "operator.write"),
    ):
        process_entry = registry.get_entry(method)
        assert process_entry is not None
        assert process_entry.required_scope == scope
        assert process_entry.generated_contract_name == method
        assert process_entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"

    # The market.* methods (SPEC-006) are legacy-style handlers: the gateway RPC
    # loader registers them and delegates through gateway/market_seam.py into
    # market/gateway_rpc.py. They are pinned by name and scope here, but they do
    # not use the generated Contract adapter, so the generic-adapter assertions
    # above deliberately exclude them.
    for method, scope in (
        ("market.install", "operator.admin"),
        ("market.uninstall", "operator.admin"),
        ("market.outdated", "operator.read"),
        ("market.index.build", "operator.admin"),
        ("market.search", "operator.read"),
        ("market.info", "operator.read"),
        ("market.sources", "operator.read"),
    ):
        process_entry = registry.get_entry(method)
        assert process_entry is not None
        assert process_entry.required_scope == scope

    source_entry = registry.get_entry("workspaces.references.read")
    assert source_entry is not None
    assert source_entry.required_scope == "operator.read"
    assert source_entry.generated_contract_name == "workspaces.references.read"
    assert source_entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
    assert source_entry.handler.__name__ == "handle_contract_method"

    entry = registry.get_entry(SESSIONS_LIST_METHOD)
    assert entry is not None
    assert entry.name == SESSIONS_LIST_METHOD
    assert entry.required_scope == SESSIONS_LIST_SCOPE
    assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
    assert entry.handler.__name__ == "handle_contract_method"

    from opensquilla.contracts.generated.v4.sessions_resolve_metadata import (
        SESSIONS_RESOLVE_METHOD,
        SESSIONS_RESOLVE_SCOPE,
    )

    entry = registry.get_entry(SESSIONS_RESOLVE_METHOD)
    assert entry is not None
    assert entry.name == SESSIONS_RESOLVE_METHOD
    assert entry.required_scope == SESSIONS_RESOLVE_SCOPE
    assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
    assert entry.handler.__name__ == "handle_contract_method"

    from opensquilla.contracts.generated.v4.chat_history_metadata import (
        CHAT_HISTORY_METHOD,
        CHAT_HISTORY_SCOPE,
    )
    from opensquilla.contracts.generated.v4.sessions_messages_hydrate_metadata import (
        SESSIONS_MESSAGES_HYDRATE_METHOD,
        SESSIONS_MESSAGES_HYDRATE_SCOPE,
    )
    from opensquilla.contracts.generated.v4.sessions_messages_snapshot_metadata import (
        SESSIONS_MESSAGES_SNAPSHOT_METHOD,
        SESSIONS_MESSAGES_SNAPSHOT_SCOPE,
    )
    from opensquilla.contracts.generated.v4.sessions_messages_subscribe_metadata import (
        SESSIONS_MESSAGES_SUBSCRIBE_METHOD,
        SESSIONS_MESSAGES_SUBSCRIBE_SCOPE,
    )
    from opensquilla.contracts.generated.v4.sessions_messages_unsubscribe_metadata import (
        SESSIONS_MESSAGES_UNSUBSCRIBE_METHOD,
        SESSIONS_MESSAGES_UNSUBSCRIBE_SCOPE,
    )
    from opensquilla.contracts.generated.v4.sessions_preview_metadata import (
        SESSIONS_PREVIEW_METHOD,
        SESSIONS_PREVIEW_SCOPE,
    )

    for method, scope in (
        (CHAT_HISTORY_METHOD, CHAT_HISTORY_SCOPE),
        (SESSIONS_MESSAGES_SUBSCRIBE_METHOD, SESSIONS_MESSAGES_SUBSCRIBE_SCOPE),
        (SESSIONS_MESSAGES_HYDRATE_METHOD, SESSIONS_MESSAGES_HYDRATE_SCOPE),
        (SESSIONS_MESSAGES_SNAPSHOT_METHOD, SESSIONS_MESSAGES_SNAPSHOT_SCOPE),
        (SESSIONS_MESSAGES_UNSUBSCRIBE_METHOD, SESSIONS_MESSAGES_UNSUBSCRIBE_SCOPE),
        (SESSIONS_PREVIEW_METHOD, SESSIONS_PREVIEW_SCOPE),
    ):
        entry = registry.get_entry(method)
        assert entry is not None
        assert entry.name == method
        assert entry.required_scope == scope
        assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
        assert entry.handler.__name__ == "handle_contract_method"

    for method in (
        "sessions.messages.snapshot.read", "transport.flow.update", "sessions.executionLog.read",
        "sessions.messages.resume", "sessions.messages.snapshot.release",
        "sessions.history.page.v2", "sessions.read.close.v2", "sessions.read.install.v2",
        "sessions.read.open.v2", "sessions.read.state.v2", "transport.sessionFlow.update.v2",
    ):
        entry = registry.get_entry(method)
        assert entry is not None
        assert entry.name == method
        assert entry.required_scope == "operator.read"
        assert entry.generated_contract_name == method
        assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
        assert entry.handler.__name__ == "handle_contract_method"

    from opensquilla.contracts.generated.v4.goals_capabilities_metadata import (
        GOALS_CAPABILITIES_METHOD,
        GOALS_CAPABILITIES_SCOPE,
    )
    from opensquilla.contracts.generated.v4.goals_clear_metadata import (
        GOALS_CLEAR_METHOD,
        GOALS_CLEAR_SCOPE,
    )
    from opensquilla.contracts.generated.v4.goals_edit_metadata import (
        GOALS_EDIT_METHOD,
        GOALS_EDIT_SCOPE,
    )
    from opensquilla.contracts.generated.v4.goals_pause_metadata import (
        GOALS_PAUSE_METHOD,
        GOALS_PAUSE_SCOPE,
    )
    from opensquilla.contracts.generated.v4.goals_reattach_metadata import (
        GOALS_REATTACH_METHOD,
        GOALS_REATTACH_SCOPE,
    )
    from opensquilla.contracts.generated.v4.goals_resume_metadata import (
        GOALS_RESUME_METHOD,
        GOALS_RESUME_SCOPE,
    )
    from opensquilla.contracts.generated.v4.goals_set_metadata import (
        GOALS_SET_METHOD,
        GOALS_SET_SCOPE,
    )
    from opensquilla.contracts.generated.v4.goals_status_metadata import (
        GOALS_STATUS_METHOD,
        GOALS_STATUS_SCOPE,
    )

    for method, scope in (
        (GOALS_STATUS_METHOD, GOALS_STATUS_SCOPE),
        (GOALS_SET_METHOD, GOALS_SET_SCOPE),
        (GOALS_CAPABILITIES_METHOD, GOALS_CAPABILITIES_SCOPE),
        (GOALS_REATTACH_METHOD, GOALS_REATTACH_SCOPE),
        (GOALS_EDIT_METHOD, GOALS_EDIT_SCOPE),
        (GOALS_PAUSE_METHOD, GOALS_PAUSE_SCOPE),
        (GOALS_RESUME_METHOD, GOALS_RESUME_SCOPE),
        (GOALS_CLEAR_METHOD, GOALS_CLEAR_SCOPE),
    ):
        entry = registry.get_entry(method)
        assert entry is not None
        assert entry.name == method
        assert entry.required_scope == scope
        assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
        assert entry.handler.__name__ == "handle_contract_method"

    from opensquilla.contracts.generated.v4.plans_cancel_run_metadata import (
        PLANS_CANCEL_RUN_METHOD,
        PLANS_CANCEL_RUN_SCOPE,
    )
    from opensquilla.contracts.generated.v4.plans_implement_metadata import (
        PLANS_IMPLEMENT_METHOD,
        PLANS_IMPLEMENT_SCOPE,
    )
    from opensquilla.contracts.generated.v4.plans_revise_metadata import (
        PLANS_REVISE_METHOD,
        PLANS_REVISE_SCOPE,
    )
    from opensquilla.contracts.generated.v4.plans_set_mode_metadata import (
        PLANS_SET_MODE_METHOD,
        PLANS_SET_MODE_SCOPE,
    )

    for method, scope in (
        (PLANS_SET_MODE_METHOD, PLANS_SET_MODE_SCOPE),
        (PLANS_REVISE_METHOD, PLANS_REVISE_SCOPE),
        (PLANS_IMPLEMENT_METHOD, PLANS_IMPLEMENT_SCOPE),
        (PLANS_CANCEL_RUN_METHOD, PLANS_CANCEL_RUN_SCOPE),
    ):
        entry = registry.get_entry(method)
        assert entry is not None
        assert entry.name == method
        assert entry.required_scope == scope
        assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
        assert entry.handler.__name__ == "handle_contract_method"

    from opensquilla.contracts.generated.v4.gateway_contract_registry import (
        GATEWAY_METHOD_CONTRACTS,
    )
    from opensquilla.gateway.adapters.sandbox_runtime_contract import (
        SANDBOX_RUNTIME_CONTRACT_METHODS,
    )

    for method in SANDBOX_RUNTIME_CONTRACT_METHODS:
        entry = registry.get_entry(method)
        assert entry is not None
        assert entry.name == method
        assert entry.required_scope == GATEWAY_METHOD_CONTRACTS[method].scope
        assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
        assert entry.handler.__name__ == "handle_contract_method"

    from opensquilla.gateway.adapters.agent_catalog_contract import (
        AGENT_CATALOG_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.artifact_workbench_contract import (
        ARTIFACT_WORKBENCH_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.channel_administration_contract import (
        CHANNEL_ADMINISTRATION_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.conversation_ancillary_contract import (
        CONVERSATION_ANCILLARY_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.cron_scheduler_contract import (
        CRON_SCHEDULER_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.observability_contract import (
        OBSERVABILITY_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.pending_input_queue_contract import (
        PENDING_INPUT_QUEUE_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.session_lifecycle_contract import (
        SESSION_LIFECYCLE_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.session_maintenance_contract import (
        SESSION_MAINTENANCE_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.skill_catalog_contract import (
        SKILL_CATALOG_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.skill_management_contract import (
        SKILL_MANAGEMENT_CONTRACT_METHODS,
    )
    from opensquilla.gateway.adapters.turn_admission_contract import (
        TURN_ADMISSION_CONTRACT_METHODS,
    )

    for method in (
        *SESSION_LIFECYCLE_CONTRACT_METHODS,
        *SESSION_MAINTENANCE_CONTRACT_METHODS,
        *TURN_ADMISSION_CONTRACT_METHODS,
        *PENDING_INPUT_QUEUE_CONTRACT_METHODS,
        *CONVERSATION_ANCILLARY_CONTRACT_METHODS,
        *AGENT_CATALOG_CONTRACT_METHODS,
        *CHANNEL_ADMINISTRATION_CONTRACT_METHODS,
        *CRON_SCHEDULER_CONTRACT_METHODS,
        *OBSERVABILITY_CONTRACT_METHODS,
        *SKILL_CATALOG_CONTRACT_METHODS,
        *SKILL_MANAGEMENT_CONTRACT_METHODS,
        *ARTIFACT_WORKBENCH_CONTRACT_METHODS,
    ):
        entry = registry.get_entry(method)
        assert entry is not None
        assert entry.name == method
        assert entry.required_scope == GATEWAY_METHOD_CONTRACTS[method].scope
        assert entry.handler.__module__ == "opensquilla.gateway.adapters.contract_method"
        assert entry.handler.__name__ == "handle_contract_method"


def test_production_cross_rpc_imports_are_forbidden_outside_loader() -> None:
    violations: list[tuple[str, int, str]] = []
    for path in _python_files(PACKAGE_ROOT):
        if path == RPC_LOADER:
            continue
        for node in ast.walk(_tree(path)):
            targets: list[str] = []
            if isinstance(node, ast.Import):
                targets.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    relative = path.relative_to(PACKAGE_ROOT)
                    package = ("opensquilla", *relative.parent.parts)
                    base = package[: len(package) - node.level + 1]
                    module = ".".join((*base, *(node.module.split(".") if node.module else ())))
                else:
                    module = node.module or ""
                if module:
                    targets.append(module)
                    if module == "opensquilla.gateway":
                        targets.extend(f"{module}.{alias.name}" for alias in node.names)
            for target in targets:
                if target.startswith(RPC_IMPLEMENTATION_PREFIX):
                    violations.append((_relative(path), node.lineno, target))

    assert violations == [], f"production modules import RPC implementations: {violations}"


def test_gateway_application_ports_do_not_delegate_to_rpc_business_bodies() -> None:
    """Concrete Ports terminate at primitives, not renamed whole RPC methods."""

    violations: list[str] = []
    for path in _python_files(GATEWAY_ROOT):
        tree = _tree(path)
        for boundary in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)):
            if not _is_application_port_boundary(boundary):
                continue
            context_attributes, injected_attributes = _constructor_bindings(boundary)
            for method in _class_methods(boundary):
                if method.name == "__init__":
                    continue
                for call in (node for node in ast.walk(method) if isinstance(node, ast.Call)):
                    callee = _terminal_ast_name(call.func)
                    if not callee.startswith(("_handle_", "_execute_", "_read_")):
                        continue
                    calls_injected_body = (
                        isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == "self"
                        and call.func.attr in injected_attributes
                    )
                    passes_rpc_context = any(
                        _contains_rpc_context_reference(value, context_attributes)
                        for value in (
                            *call.args,
                            *(keyword.value for keyword in call.keywords),
                        )
                    )
                    if calls_injected_body or passes_rpc_context:
                        violations.append(
                            f"{_relative(path)}:{call.lineno}: "
                            f"{boundary.name}.{method.name} delegates to {callee}"
                        )

    assert violations == [], (
        "Gateway Application Ports must invoke neutral runtime primitives, not "
        "whole RPC business bodies:\n" + "\n".join(violations)
    )


def test_gateway_application_ports_do_not_rebuild_wire_requests_for_rpc_context() -> None:
    """Typed commands cannot make a dict/RpcContext round trip behind a Port."""

    violations: list[str] = []
    for path in _python_files(GATEWAY_ROOT):
        tree = _tree(path)
        for boundary in (node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)):
            if not _is_application_port_boundary(boundary):
                continue
            context_attributes, injected_attributes = _constructor_bindings(boundary)
            if not context_attributes:
                continue
            for method in _class_methods(boundary):
                if method.name == "__init__":
                    continue
                mapping_bindings = _mapping_bindings(method)
                semantic_parameters = _semantic_parameters(method)
                for call in (node for node in ast.walk(method) if isinstance(node, ast.Call)):
                    values = [
                        *call.args,
                        *(keyword.value for keyword in call.keywords),
                    ]
                    if not any(
                        _contains_rpc_context_reference(value, context_attributes)
                        for value in values
                    ):
                        continue
                    callee = _terminal_ast_name(call.func) or ast.unparse(call.func)
                    calls_injected_dependency = (
                        isinstance(call.func, ast.Attribute)
                        and isinstance(call.func.value, ast.Name)
                        and call.func.value.id == "self"
                        and call.func.attr in injected_attributes
                    )
                    rebuilds_wire_mapping = any(
                        _mapping_expression(
                            value,
                            mapping_bindings,
                            semantic_parameters,
                        )
                        for value in values
                        if not _contains_rpc_context_reference(value, context_attributes)
                    )
                    if not (calls_injected_dependency or rebuilds_wire_mapping):
                        continue
                    reason = (
                        "calls an injected dependency with RpcContext"
                        if calls_injected_dependency
                        else "passes a reconstructed mapping with RpcContext"
                    )
                    violations.append(
                        f"{_relative(path)}:{call.lineno}: "
                        f"{boundary.name}.{method.name} {reason} via {callee}"
                    )

    assert violations == [], (
        "Gateway Application Ports must pass typed values to concrete services; "
        "they cannot reconstruct wire mappings or inject whole-method callbacks:\n"
        + "\n".join(violations)
    )


def test_r3_application_modules_do_not_depend_on_gateway_context() -> None:
    violations: list[str] = []
    for relative in R3_APPLICATION_MODULE_FILES:
        path = ROOT / relative
        tree = _tree(path)
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").startswith(
                "opensquilla.gateway"
            ):
                violations.append(f"{relative}:{node.lineno}: imports {node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("opensquilla.gateway"):
                        violations.append(f"{relative}:{node.lineno}: imports {alias.name}")
            elif isinstance(node, ast.Name) and node.id == "RpcContext":
                violations.append(f"{relative}:{node.lineno}: references RpcContext")

    assert violations == [], "R3 Application Modules crossed the Gateway seam:\n" + "\n".join(
        violations
    )
