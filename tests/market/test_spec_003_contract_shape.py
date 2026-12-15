"""SPEC-003 contract-shape tests for src/opensquilla/market/plugin_contract.py.

These tests pin the *declaration-time* shape of the plugin format: the
manifest fields, the P1 sandbox rule, the CONDITIONAL command rule and the
reserved-hooks rule that the t15 spike concluded (specs/spikes/, R1–R6).
No loader, no engine import, no network -- stdlib + pytest only (SPEC-000 V5,
ADR 0007 zero-diff red line).

Naming per SPEC-000 §0.2: test_spec_003_<behavior>.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src"
if str(SRC) not in sys.path:  # standalone-run fallback when src/ isn't installed
    sys.path.insert(0, str(SRC))

from opensquilla.market import plugin_contract as pc  # noqa: E402

EXAMPLES = Path(__file__).resolve().parents[2] / "specs" / "examples"


def minimal(**overrides):
    payload = {
        "schema_version": 1,
        "id": "demo.example-provider",
        "name": "Example Provider",
    }
    payload.update(overrides)
    return payload


def tool(name="demo_tool", domain="network", **extra):
    base = {"name": name, "description": "demo tool", "sandbox_domain": domain}
    base.update(extra)
    return base


def rpc_command(name="demo_status", surface="channel", method="market.status"):
    return {"name": name, "execution": {surface: {"kind": "rpc", "rpc_method": method}}}


# ---------------------------------------------------------------------------
# test_spec_003_contract_shape -- SPEC-003 §8 bullet 1
# ---------------------------------------------------------------------------


def test_spec_003_contract_shape():
    manifest = pc.parse_manifest(
        minimal(
            version="0.3",
            entry="example_provider.impl",
            tools=[tool()],
            commands=[rpc_command()],
            hooks=["after_tool"],
            permissions={"requested": ["network:outbound"]},
        )
    )
    assert manifest.schema_version == pc.MANIFEST_SCHEMA_VERSION
    assert manifest.id == "demo.example-provider"
    assert manifest.name == "Example Provider"
    assert manifest.version == "0.3"
    assert manifest.entry == "example_provider.impl"
    # §3.2 field-status table (machine-readable twin)
    assert manifest.tool_status == pc.FIELD_STATUS["tools"] == "installable"
    assert manifest.command_status == pc.FIELD_STATUS["commands"] == "conditional"
    assert manifest.hooks_status == pc.FIELD_STATUS["hooks"] == "reserved_not_wired"
    assert pc.FIELD_STATUS["rpc_methods"] == "forbidden_v1"
    # declared content survived parsing
    (decl_tool,) = manifest.tools
    assert decl_tool.name == "demo_tool" and decl_tool.sandbox_domain == "network"
    (decl_cmd,) = manifest.commands
    assert decl_cmd.execution["channel"].kind == "rpc"
    assert decl_cmd.execution["channel"].rpc_method == "market.status"
    assert manifest.hooks.hooks[0].name == "after_tool"
    assert manifest.permissions.requested == ("network:outbound",)


def test_spec_003_required_fields_fail_closed():
    manifest, diagnostics = pc.validate_manifest({"name": "no id"})
    codes = {d.code for d in diagnostics}
    assert "PLUGIN_MANIFEST_SCHEMA_VERSION_UNSUPPORTED" in codes
    assert "PLUGIN_ID_INVALID" in codes  # id missing -> pattern check fires
    with pytest.raises(pc.PluginManifestError):
        pc.parse_manifest({"name": "no id"})


def test_spec_003_id_reuses_spec001_namespace():
    # SPEC-003 §3.2: plugin ids must use the SPEC-001 ID_RE alphabet.
    from opensquilla.market import contracts as mc

    for good in ("demo.example-provider", "a", "z9._-x"):
        assert pc.PLUGIN_ID_RE.match(good) and mc.ID_RE.match(good)
    for bad in ("Demo.upper", " lead", "", "trailing ", "ünïcode"):
        assert not pc.PLUGIN_ID_RE.match(bad)


def test_spec_003_entry_must_be_dotted_module_path():
    for good in ("example_provider", "example_provider.impl", "_pkg.sub.mod2"):
        assert pc.ENTRY_RE.match(good)
    for bad in ("src/example_provider.py", "example provider", "1mod", "mod."):
        assert not pc.ENTRY_RE.match(bad)
    # entry required when there is anything to register
    with pytest.raises(pc.PluginManifestError) as excinfo:
        pc.parse_manifest(minimal(tools=[tool()]))
    assert "PLUGIN_ENTRY_REQUIRED" in excinfo.value.codes()


# ---------------------------------------------------------------------------
# test_spec_003_p1_sandbox_rule -- SPEC-003 §8 bullet 2 / R2 / P1
# ---------------------------------------------------------------------------


def test_spec_003_p1_sandbox_rule():
    # legal domains pass
    for domain in sorted(pc.PLUGIN_TOOL_SANDBOX_DOMAINS):
        manifest = pc.parse_manifest(minimal(entry="e.impl", tools=[tool(domain=domain)]))
        assert manifest.tools[0].sandbox_domain == domain
    # missing sandbox_domain refused (no implicit non-enforcing default)
    bad = tool()
    del bad["sandbox_domain"]
    manifest, diagnostics = pc.validate_manifest(minimal(entry="e.impl", tools=[bad]))
    codes = [d.code for d in diagnostics if d.severity == "error"]
    assert pc.P1_SANDBOX_DOMAIN_REQUIRED in codes
    # custom refused outright: custom(kind="") carries enforce=False
    manifest, diagnostics = pc.validate_manifest(
        minimal(entry="e.impl", tools=[tool(domain="custom")])
    )
    p1 = [d for d in diagnostics if d.code == pc.P1_SANDBOX_DOMAIN_REQUIRED]
    assert p1 and "custom" in p1[0].message
    # unknown domain refused
    with pytest.raises(pc.PluginManifestError):
        pc.parse_manifest(minimal(entry="e.impl", tools=[tool(domain="teleport")]))
    # duplicate tool name refused
    with pytest.raises(pc.PluginManifestError) as excinfo:
        pc.parse_manifest(minimal(entry="e.impl", tools=[tool(), tool()]))
    assert "PLUGIN_TOOL_DUPLICATE" in excinfo.value.codes()


def test_spec_003_p1_constants_match_contract():
    # The three enforcing-factory domains named by SPEC-003 §5 P1.
    assert pc.PLUGIN_TOOL_SANDBOX_DOMAINS == frozenset({"process", "filesystem", "network"})
    assert pc.P1_SANDBOX_DOMAIN_REQUIRED == "PLUGIN_TOOL_SANDBOX_MISSING"
    assert pc.NAME_CONFLICT_CHECK == "PLUGIN_NAME_CONFLICT_CHECK"


# ---------------------------------------------------------------------------
# test_spec_003_commands_conditional -- SPEC-003 §8 bullet 3 / R3
# ---------------------------------------------------------------------------


def test_spec_003_commands_conditional():
    manifest = pc.parse_manifest(minimal(entry="e.impl", commands=[rpc_command()]))
    (cmd,) = manifest.commands
    assert cmd.repl_executable is False  # S2: REPL if-chains ignore the registry
    assert "上游注册" in cmd.install_hint  # §3.3 mandated wording, not a silent no-op
    # non-rpc kind refused
    bad = {"name": "demo_run", "execution": {"channel": {"kind": "local", "rpc_method": "x.y"}}}
    manifest, diagnostics = pc.validate_manifest(minimal(entry="e.impl", commands=[bad]))
    codes = [d.code for d in diagnostics if d.severity == "error"]
    assert "PLUGIN_COMMAND_KIND_UNSUPPORTED" in codes
    # new rpc_method without a reference is refused (table locked at import)
    bad2 = {"name": "demo_stat", "execution": {"channel": {"kind": "rpc"}}}
    manifest, diagnostics = pc.validate_manifest(minimal(entry="e.impl", commands=[bad2]))
    codes = [d.code for d in diagnostics if d.severity == "error"]
    assert "PLUGIN_COMMAND_RPC_METHOD_REQUIRED" in codes
    # plugin-declared rpc_methods namespace itself is forbidden in v1
    with pytest.raises(pc.PluginManifestError) as excinfo:
        pc.parse_manifest(minimal(entry="e.impl", rpc_methods=["demo.ping"]))
    assert "PLUGIN_RPC_METHODS_FORBIDDEN" in excinfo.value.codes()
    # command name alphabet (no leading slash -- the registry stores bare words)
    assert not pc.PLUGIN_COMMAND_NAME_RE.match("/demo")


# ---------------------------------------------------------------------------
# test_spec_003_hooks_reserved_not_wired -- SPEC-003 §8 bullet 4 / R4
# ---------------------------------------------------------------------------


def test_spec_003_hooks_reserved_not_wired():
    # legal list passes but warns
    manifest, diagnostics = pc.validate_manifest(minimal(entry="e.impl", hooks=["after_tool"]))
    warnings = [d for d in diagnostics if d.severity == "warning"]
    assert [w.code for w in warnings] == ["PLUGIN_HOOKS_NOT_WIRED"]
    assert manifest.hooks.wired is False
    assert "tool_hooks" in manifest.hooks.activation_condition
    # non-list refused
    with pytest.raises(pc.PluginManifestError):
        pc.parse_manifest(minimal(entry="e.impl", hooks="after_tool"))
    # bad hook name refused
    with pytest.raises(pc.PluginManifestError) as excinfo:
        pc.parse_manifest(minimal(entry="e.impl", hooks=["After Tool!"]))
    assert "PLUGIN_HOOK_NAME_INVALID" in excinfo.value.codes()


# ---------------------------------------------------------------------------
# test_spec_003_manifest_loss_aware -- SPEC-003 §8 bullet 5 / SPEC-001 I3
# ---------------------------------------------------------------------------


def test_spec_003_manifest_loss_aware():
    payload = minimal(
        entry="e.impl",
        tools=[tool(), {"name": "t2", "sandbox_domain": "filesystem", "ui_slot": "statusbar"}],
        future_field={"deep": ["value"]},
    )
    manifest = pc.parse_manifest(payload)
    assert manifest.extra["future_field"] == {"deep": ["value"]}
    assert manifest.tools[1].extra["ui_slot"] == "statusbar"
    emitted = pc.to_payload(manifest)
    assert emitted["future_field"] == {"deep": ["value"]}
    assert emitted["tools"][1]["ui_slot"] == "statusbar"
    # round-trip is stable (parse(emit(parse(x))) == parse(x))
    again = pc.parse_manifest(emitted)
    assert pc.to_payload(again) == emitted


def test_spec_003_permissions_granted_only_via_transaction():
    # P2: the manifest may request, never grant.
    manifest, diagnostics = pc.validate_manifest(
        minimal(permissions={"requested": ["fs:read"], "granted": ["fs:read"]})
    )
    codes = [d.code for d in diagnostics if d.severity == "error"]
    assert "PLUGIN_PERMISSIONS_GRANTED_IN_MANIFEST" in codes


def test_spec_003_parse_manifest_strict_reads_file(tmp_path):
    target = tmp_path / pc.MANIFEST_FILENAME
    target.write_text(json.dumps(minimal(entry="e.impl", tools=[tool()])), encoding="utf-8")
    manifest = pc.parse_manifest_strict(str(target))
    assert manifest.tools[0].sandbox_domain == "network"


def test_spec_003_module_is_stdlib_and_engine_free():
    # ADR 0007 red line: the contract file must not import engine/hub internals
    # nor anything outside the stdlib + its own package.
    import ast

    tree = ast.parse(
        (SRC / "opensquilla" / "market" / "plugin_contract.py").read_text(encoding="utf-8")
    )
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    assert not any(name.startswith("opensquilla.engine") for name in imports)
    assert not any(name.startswith("opensquilla.skills") for name in imports)
    forbidden_third_party = {"httpx", "pydantic", "structlog", "rich", "numpy"}
    assert not (imports & forbidden_third_party)


# ---------------------------------------------------------------------------
# shipped examples under specs/examples/ (SPEC-003 §8 last bullet)
# ---------------------------------------------------------------------------


def test_spec_003_shipped_example_is_valid():
    payload = json.loads((EXAMPLES / "plugin.demo.json").read_text(encoding="utf-8"))
    manifest, diagnostics = pc.validate_manifest(payload)
    errors = [d for d in diagnostics if d.severity == "error"]
    assert not errors, errors
    # The one warning is the deliberate hooks declaration (§3.4 / R4).
    assert [d.code for d in diagnostics if d.severity == "warning"] == ["PLUGIN_HOOKS_NOT_WIRED"]
    assert manifest is not None and manifest.command_status == "conditional"


def test_spec_003_shipped_broken_examples_are_refused():
    broken = sorted((EXAMPLES / "broken").glob("plugin-broken-*.json"))
    assert broken, "SPEC-003 §8 requires deliberate broken samples under specs/examples/broken/"
    codes_per_file: dict[str, list[str]] = {}
    for path in broken:
        payload = json.loads(path.read_text(encoding="utf-8"))
        with pytest.raises(pc.PluginManifestError) as excinfo:
            pc.parse_manifest(payload)
        codes_per_file[path.name] = list(excinfo.value.codes())
    assert pc.P1_SANDBOX_DOMAIN_REQUIRED in codes_per_file["plugin-broken-sandbox.json"]
    assert "PLUGIN_RPC_METHODS_FORBIDDEN" in codes_per_file["plugin-broken-rpc.json"]
