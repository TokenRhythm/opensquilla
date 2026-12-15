"""Tests for the aggregate Gateway v4 Contract generation runner."""

from __future__ import annotations

import copy
import hashlib
import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest

from scripts.contracts import generate_gateway_contracts as runner


def _method_schema(name: str) -> dict[str, Any]:
    pascal = "".join(part.title() for part in name.replace("_", ".").split("."))
    request = f"{pascal}RequestFrame"
    params = f"{pascal}Params"
    response = f"{pascal}ResponseFrame"
    result = f"{pascal}Result"
    return {
        "$schema": runner.JSON_SCHEMA_2020_12,
        "$id": f"https://opensquilla.dev/contracts/gateway/v4/{name}.schema.json",
        "type": "object",
        "x-opensquilla-wire": {
            "protocol": "opensquilla-websocket-json",
            "version": 4,
            "compatibility": "exact-json-tree",
        },
        "x-opensquilla-codegen": copy.deepcopy(runner.PINNED_CODEGEN),
        "x-opensquilla-method": {
            "name": name,
            "kind": "query",
            "scope": "operator.read",
            "guestAllowed": False,
            "idempotency": "read-only",
            "timeout": {"policy": "caller"},
            "capability": {"kind": "method-availability", "name": name},
            "errors": [{"code": "INTERNAL_ERROR"}],
            "request": f"#/$defs/{request}",
            "params": f"#/$defs/{params}",
            "response": f"#/$defs/{response}",
            "result": f"#/$defs/{result}",
        },
        "$defs": {
            request: {"type": "object"},
            params: {"type": "object"},
            response: {"type": "object"},
            result: {"type": "object"},
        },
    }


def _write_schema(root: Path, relative: str, document: dict[str, Any]) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_discovery_scans_every_schema_in_stable_path_order(tmp_path: Path) -> None:
    _write_schema(
        tmp_path,
        "workspaces/workspaces-list.schema.json",
        _method_schema("workspaces.list"),
    )
    _write_schema(
        tmp_path,
        "sessions/sessions-resolve.schema.json",
        _method_schema("sessions.resolve"),
    )

    specs = runner.discover_contracts(tmp_path)

    assert [spec.wire_name for spec in specs] == [
        "sessions.resolve",
        "workspaces.list",
    ]
    assert specs[0].python_stem == "sessions_resolve"
    assert specs[0].typescript_stem == "sessionsResolve"
    assert specs[0].semantic_kind == "query"
    assert specs[0].targets == (
        ("request", "SessionsResolveRequestFrame"),
        ("params", "SessionsResolveParams"),
        ("response", "SessionsResolveResponseFrame"),
        ("result", "SessionsResolveResult"),
    )


def test_event_contract_uses_declared_frame_as_validator_target(tmp_path: Path) -> None:
    document = _method_schema("sessions.changed")
    document.pop("x-opensquilla-method")
    document["x-opensquilla-event"] = {
        "name": "sessions.changed",
        "frame": "#/$defs/SessionsChangedEventFrame",
        "delivery": "live-only-best-effort",
        "schemaVersion": 1,
    }
    document["$defs"] = {"SessionsChangedEventFrame": {"type": "object"}}
    schema = _write_schema(
        tmp_path,
        "sessions/sessions-changed.schema.json",
        document,
    )

    spec = runner.load_contract(schema, contract_root=tmp_path)

    assert spec.contract_type == "event"
    assert spec.semantic_kind == "event"
    assert spec.targets == (("frame", "SessionsChangedEventFrame"),)


def test_event_contract_rejects_boolean_schema_version(tmp_path: Path) -> None:
    document = _method_schema("sessions.changed")
    document.pop("x-opensquilla-method")
    document["x-opensquilla-event"] = {
        "name": "sessions.changed",
        "frame": "#/$defs/SessionsChangedEventFrame",
        "delivery": "live-only-best-effort",
        "schemaVersion": True,
    }
    document["$defs"] = {"SessionsChangedEventFrame": {"type": "object"}}
    schema = _write_schema(
        tmp_path,
        "sessions/sessions-changed.schema.json",
        document,
    )

    with pytest.raises(runner.ContractConfigurationError, match="positive integer"):
        runner.load_contract(schema, contract_root=tmp_path)


def test_event_python_renderer_tightens_reachable_optional_fields() -> None:
    spec = next(
        spec for spec in runner.discover_contracts() if spec.wire_name == "sessions.changed"
    )
    generated = (
        "from pydantic import BaseModel\n\n"
        "class SessionsChangedCanonicalPayload(BaseModel):\n"
        "    schema_version: StrictInt\n"
        "    run_status: StrictStr | None = None\n\n"
        "class SessionsChangedLegacyPayload(BaseModel):\n"
        "    run_status: StrictStr | None = None\n"
    )

    rendered = runner._normalise_optional_non_nullable_defaults(spec, generated)

    assert rendered.count("run_status: StrictStr = None  # type: ignore[assignment]") == 2


def test_json_number_renderer_accepts_one_line_pydantic_imports() -> None:
    spec = next(
        spec for spec in runner.discover_contracts() if spec.wire_name == "sessions.changed"
    )
    generated = (
        "from __future__ import annotations\n"
        "\n"
        "from pydantic import BaseModel, StrictInt\n\n"
        "class SessionsChangedCanonicalPayload(BaseModel):\n"
        "    schema_version: StrictInt = Field(..., ge=1, le=1)\n"
    )

    rendered = runner._normalise_json_number_types(spec, generated)

    assert "from typing import Annotated, Any" in rendered
    assert "_JsonInteger = Annotated[" in rendered
    assert "schema_version: _JsonInteger" in rendered


def test_duplicate_wire_names_are_rejected(tmp_path: Path) -> None:
    _write_schema(tmp_path, "a/first.schema.json", _method_schema("sessions.resolve"))
    duplicate = _method_schema("sessions.resolve")
    duplicate["$id"] = "https://opensquilla.dev/contracts/gateway/v4/duplicate.schema.json"
    _write_schema(tmp_path, "b/second.schema.json", duplicate)

    with pytest.raises(runner.ContractConfigurationError, match="duplicate method Contract"):
        runner.discover_contracts(tmp_path)


def test_contract_cannot_overwrite_aggregate_registry(tmp_path: Path) -> None:
    _write_schema(
        tmp_path,
        "gateway-contract-registry.schema.json",
        _method_schema("gateway.registry"),
    )

    with pytest.raises(runner.ContractConfigurationError, match="aggregate registry"):
        runner.discover_contracts(tmp_path)


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (
            lambda schema: schema.update({"$schema": "http://json-schema.org/draft-07/schema#"}),
            "2020-12",
        ),
        (lambda schema: schema.pop("x-opensquilla-codegen"), "pinned toolchain"),
        (lambda schema: schema["x-opensquilla-method"].pop("scope"), "scope"),
        (
            lambda schema: schema["x-opensquilla-method"].update({"guestAllowed": "yes"}),
            "guestAllowed",
        ),
        (lambda schema: schema["x-opensquilla-method"].pop("errors"), "errors"),
        (
            lambda schema: schema["x-opensquilla-wire"].update({"protocol": "invented-wire"}),
            "protocol",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].update({"name": "Sessions Invalid"}),
            "method name",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].update({"scope": "operator/read"}),
            "scope",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].update({"kind": "stream"}),
            "method kind",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].update({"idempotency": "sometimes"}),
            "idempotency",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].pop("timeout"),
            "timeout",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].update(
                {"timeout": {"policy": "whenever"}}
            ),
            "timeout policy",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].pop("capability"),
            "capability",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].update(
                {"capability": {"kind": "method-availability", "name": "bad name"}}
            ),
            "capability name",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].update(
                {"errors": [{"code": "bad-code"}]}
            ),
            "error code",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].pop("params"),
            "local \\$defs reference",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].pop("result"),
            "local \\$defs reference",
        ),
        (
            lambda schema: schema["x-opensquilla-method"].update({"result": "#/$defs/not-legal"}),
            "legal identifier",
        ),
    ],
)
def test_invalid_generation_metadata_fails_before_tool_execution(
    tmp_path: Path,
    mutation: object,
    message: str,
) -> None:
    document = _method_schema("sessions.resolve")
    assert callable(mutation)
    mutation(document)
    schema = _write_schema(tmp_path, "sessions/sessions-resolve.schema.json", document)

    with pytest.raises(runner.ContractConfigurationError, match=message):
        runner.load_contract(schema, contract_root=tmp_path)


@pytest.mark.parametrize(
    "error_code",
    (
        "onboarding.channel.invalid",
        "onboarding.channel.not_found",
    ),
)
def test_only_declared_legacy_channel_error_codes_allow_dots(
    tmp_path: Path,
    error_code: str,
) -> None:
    document = _method_schema("onboarding.channel.probe")
    document["x-opensquilla-method"]["errors"] = [
        {"code": error_code},
        {"code": "INTERNAL_ERROR"},
    ]
    schema = _write_schema(
        tmp_path,
        "platform/onboarding-channel-probe.schema.json",
        document,
    )

    spec = runner.load_contract(schema, contract_root=tmp_path)

    assert spec.metadata["errors"][0]["code"] == error_code


@pytest.mark.parametrize(
    "error_code",
    (
        "migration.invalid_params",
        "migration.candidate_unavailable",
        "migration.unavailable",
        "migration.preview_unavailable",
    ),
)
def test_only_declared_legacy_migration_error_codes_allow_dots(
    tmp_path: Path,
    error_code: str,
) -> None:
    document = _method_schema("migration.sources.preview")
    document["x-opensquilla-method"]["errors"] = [
        {"code": error_code},
        {"code": "INTERNAL_ERROR"},
    ]
    schema = _write_schema(
        tmp_path,
        "platform/migration-sources-preview.schema.json",
        document,
    )

    spec = runner.load_contract(schema, contract_root=tmp_path)

    assert spec.metadata["errors"][0]["code"] == error_code


def test_undeclared_migration_dotted_error_code_remains_rejected(
    tmp_path: Path,
) -> None:
    document = _method_schema("migration.sources.preview")
    document["x-opensquilla-method"]["errors"] = [{"code": "migration.unknown"}]
    schema = _write_schema(
        tmp_path,
        "platform/migration-sources-preview.schema.json",
        document,
    )

    with pytest.raises(runner.ContractConfigurationError, match="error code"):
        runner.load_contract(schema, contract_root=tmp_path)


def test_undeclared_dotted_error_code_remains_rejected(tmp_path: Path) -> None:
    document = _method_schema("onboarding.channel.probe")
    document["x-opensquilla-method"]["errors"] = [{"code": "onboarding.channel.unknown"}]
    schema = _write_schema(
        tmp_path,
        "platform/onboarding-channel-probe.schema.json",
        document,
    )

    with pytest.raises(runner.ContractConfigurationError, match="error code"):
        runner.load_contract(schema, contract_root=tmp_path)


def test_only_the_legacy_status_root_method_is_accepted(tmp_path: Path) -> None:
    status = _write_schema(
        tmp_path,
        "runtime-status.schema.json",
        _method_schema("status"),
    )
    assert runner.load_contract(status, contract_root=tmp_path).wire_name == "status"

    health = _write_schema(
        tmp_path,
        "health.schema.json",
        _method_schema("health"),
    )
    with pytest.raises(runner.ContractConfigurationError, match="method name"):
        runner.load_contract(health, contract_root=tmp_path)


def test_exact_legacy_sandbox_create_directory_method_is_accepted(
    tmp_path: Path,
) -> None:
    document = _method_schema("sandbox.path.create_directory")
    method = document["x-opensquilla-method"]
    method["name"] = "sandbox.path.create-directory"
    method["capability"]["name"] = "sandbox.path.create-directory"
    schema = _write_schema(
        tmp_path,
        "sandbox/sandbox-path-create-directory.schema.json",
        document,
    )

    spec = runner.load_contract(schema, contract_root=tmp_path)

    assert spec.wire_name == "sandbox.path.create-directory"
    assert spec.python_stem == "sandbox_path_create_directory"
    assert spec.typescript_stem == "sandboxPathCreateDirectory"
    assert spec.constant_prefix == "SANDBOX_PATH_CREATE_DIRECTORY"


@pytest.mark.parametrize("metadata_key", ["name", "capability"])
@pytest.mark.parametrize(
    "wire_name",
    [
        "sandbox.path.create-file",
        "sandbox.path.-create",
        "sandbox.path.create--directory",
        "sandbox.path.create-directory-",
    ],
)
def test_other_hyphenated_method_and_capability_names_remain_illegal(
    tmp_path: Path,
    metadata_key: str,
    wire_name: str,
) -> None:
    document = _method_schema("sandbox.path.create_directory")
    method = document["x-opensquilla-method"]
    if metadata_key == "name":
        method["name"] = wire_name
    else:
        method["capability"]["name"] = wire_name
    schema = _write_schema(
        tmp_path,
        "sandbox/sandbox-path-create-directory.schema.json",
        document,
    )

    with pytest.raises(runner.ContractConfigurationError, match=metadata_key):
        runner.load_contract(schema, contract_root=tmp_path)


def test_only_the_exact_production_sessions_list_schema_is_grandfathered(
    tmp_path: Path,
) -> None:
    production = next(
        spec for spec in runner.discover_contracts() if spec.wire_name == "sessions.list"
    )
    assert production.semantic_kind == "query"
    assert production.metadata.get("timeout") is None
    assert production.metadata.get("capability") is None

    copied_document = json.loads(production.schema.read_text(encoding="utf-8"))
    copied_schema = _write_schema(
        tmp_path,
        "sessions/sessions-list.schema.json",
        copied_document,
    )
    with pytest.raises(runner.ContractConfigurationError, match="repository-pinned toolchain"):
        runner.load_contract(copied_schema, contract_root=tmp_path)
    copied_document["x-opensquilla-codegen"] = runner.PINNED_CODEGEN
    _write_schema(tmp_path, "sessions/sessions-list.schema.json", copied_document)
    with pytest.raises(runner.ContractConfigurationError, match="declare kind"):
        runner.load_contract(copied_schema, contract_root=tmp_path)


@pytest.mark.parametrize(
    ("lifecycle", "canonical_alias", "message"),
    [
        ("legacy", None, "canonicalAlias"),
        ("stable", "exec.approval.status", "stable method"),
        ("legacy", "bad alias", "canonicalAlias"),
    ],
)
def test_legacy_method_lifecycle_requires_one_legal_canonical_alias(
    tmp_path: Path,
    lifecycle: str,
    canonical_alias: str | None,
    message: str,
) -> None:
    document = _method_schema("plugin.approval.status")
    method = document["x-opensquilla-method"]
    method["lifecycle"] = lifecycle
    if canonical_alias is not None:
        method["canonicalAlias"] = canonical_alias
    schema = _write_schema(
        tmp_path,
        "approvals/plugin-approval-status.schema.json",
        document,
    )

    with pytest.raises(runner.ContractConfigurationError, match=message):
        runner.load_contract(schema, contract_root=tmp_path)


def test_codegen_provenance_inputs_use_lf_line_endings() -> None:
    # Provenance hashes use raw bytes. A clean Git status can still hide CRLF
    # worktree inputs that generate different hashes from an LF CI checkout.
    inputs = [
        Path(runner.__file__),
        runner.AJV_GENERATOR,
        runner.PRODUCTION_TARGET_MANIFEST,
        *(spec.schema for spec in runner.discover_contracts()),
    ]
    non_lf_inputs = [
        path.relative_to(runner.ROOT).as_posix()
        for path in inputs
        if b"\r" in path.read_bytes()
    ]
    assert non_lf_inputs == [], "Normalize Contract provenance inputs to LF before codegen"


def test_compatibility_manifest_is_schema_derived_and_deterministic() -> None:
    specs = runner.discover_contracts()

    first = runner.render_compatibility_manifest(specs)
    second = runner.render_compatibility_manifest(specs)
    manifest = json.loads(first)

    assert first == second
    assert runner.COMPATIBILITY_MANIFEST_OUTPUT.read_text(encoding="utf-8") == first
    assert manifest["format"] == 1
    assert manifest["protocol"] == runner.GATEWAY_PROTOCOL
    assert manifest["wireVersion"] == 4
    assert manifest["source"] == {
        "schemaCount": 226,
        "methodCount": 216,
        "eventFamilyCount": 10,
        "schemaTreeSha256": runner._schema_tree_digest(specs),
        "generatorSha256": runner._generator_digest(),
        "toolchains": {
            "ordinaryTypes": {
                "python": {
                    "tool": "datamodel-code-generator",
                    "version": "0.81.0",
                    "target": "pydantic_v2.BaseModel",
                },
                "typescript": {"tool": "json-schema-to-typescript", "version": "16.0.0"},
            },
            "legacyTypes": {
                "python": {
                    "tool": "datamodel-code-generator",
                    "version": "0.81.0",
                    "target": "pydantic_v2.BaseModel",
                },
                "typescript": {"tool": "json-schema-to-typescript", "version": "15.0.4"},
            },
            "runtimeValidation": {
                "tool": "ajv",
                "version": "8.20.0",
                "mode": "standalone-adapter-only",
            },
        },
    }
    assert any(entry["name"] == "skills.install.status" for entry in manifest["methods"])
    assert {
        "skills.candidates", "skills.setEnabled",
        "sessions.sidechat.create", "sessions.sidechat.close",
    }.issubset(
        {entry["name"] for entry in manifest["methods"]}
    )
    assert Counter(entry["lifecycle"] for entry in manifest["methods"]) == {
        "stable": 213,
        "legacy": 3,
    }
    assert [
        entry["lifecycle"]
        for entry in manifest["methods"]
        if entry["name"] == "telemetry.product_active.record"
    ] == ["stable"]
    profile_save_activate = next(
        entry
        for entry in manifest["methods"]
        if entry["name"] == "onboarding.llmProfile.upsertAndActivate"
    )
    assert profile_save_activate["lifecycle"] == "stable"
    assert profile_save_activate["schema"] == (
        "platform/onboarding-llm-profile-upsert-and-activate.schema.json"
    )
    plan_presentation = next(
        entry for entry in manifest["methods"] if entry["name"] == "plans.setPresentation"
    )
    assert plan_presentation["lifecycle"] == "stable"
    assert plan_presentation["schema"] == "plans/plans-set-presentation.schema.json"
    capacity_resolve = next(
        entry for entry in manifest["methods"] if entry["name"] == "models.capacity.resolve"
    )
    assert capacity_resolve["lifecycle"] == "stable"
    assert capacity_resolve["schema"] == "platform/models-capacity-resolve.schema.json"
    receipt_lookup = next(
        entry for entry in manifest["methods"] if entry["name"] == "turns.receipt.get"
    )
    assert receipt_lookup["lifecycle"] == "stable"
    assert receipt_lookup["schema"] == "conversation/turns-receipt-get.schema.json"
    assert {
        entry["name"]: entry["canonicalName"]
        for entry in manifest["methods"]
        if entry["lifecycle"] == "legacy"
    } == {
        "plugin.approval.status": "exec.approval.status",
        "plugin.approval.resolve": "exec.approval.resolve",
        "plugin.approval.extend": "exec.approval.extend",
    }
    assert all(
        runner.SHA256_PATTERN.fullmatch(entry["schemaSha256"])
        for entry in [*manifest["methods"], *manifest["events"]]
    )
    event_families = {entry["family"]: entry for entry in manifest["events"]}
    assert len(event_families) == 10
    assert event_families["models.routing.changed"]["wireNames"] == ["models.routing.changed"]
    assert event_families["transport.flow.dirty"]["wireNames"] == ["transport.flow.dirty"]
    assert "session.event.artifact_state" in event_families["conversation.events"]["wireNames"]
    assert "session.event.artifact_state" in event_families["document.state_changed"]["wireNames"]
    assert "private" not in first.lower()
    assert "allowlist" not in first.lower()


def test_generator_digest_is_not_repeated_in_per_contract_headers() -> None:
    specs = runner.discover_contracts()
    spec = next(spec for spec in specs if not spec.uses_legacy_generator)

    header = runner._header(spec, "#")
    assert header.splitlines() == [
        "# @generated by scripts/contracts/generate_gateway_contracts.py; do not edit.",
        f"# source-sha256: {hashlib.sha256(spec.schema.read_bytes()).hexdigest()}",
    ]

    registration_header = runner._registration_header(specs)
    assert "# sources-sha256: " in registration_header
    assert f"# generator-sha256: {runner._generator_digest()}" in registration_header

    manifest = json.loads(runner.render_compatibility_manifest(specs))
    assert manifest["source"]["generatorSha256"] == runner._generator_digest()


@pytest.mark.parametrize(
    "event_targets",
    [
        {},
        {
            "frame": "#/$defs/SessionsChangedEventFrame",
            "payload": "#/$defs/SessionsChangedEventFrame",
        },
    ],
)
def test_event_requires_exactly_one_frame_or_payload(
    tmp_path: Path,
    event_targets: dict[str, str],
) -> None:
    document = _method_schema("sessions.changed")
    document.pop("x-opensquilla-method")
    document["x-opensquilla-event"] = {
        "name": "sessions.changed",
        "delivery": "live-only-best-effort",
        "schemaVersion": 1,
        **event_targets,
    }
    document["$defs"] = {"SessionsChangedEventFrame": {"type": "object"}}
    schema = _write_schema(
        tmp_path,
        "sessions/sessions-changed.schema.json",
        document,
    )

    with pytest.raises(runner.ContractConfigurationError, match="exactly one"):
        runner.load_contract(schema, contract_root=tmp_path)


def test_aggregate_run_dispatches_every_discovered_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    generic_schema = _write_schema(
        tmp_path,
        "sessions/sessions-resolve.schema.json",
        _method_schema("sessions.resolve"),
    )
    legacy = next(spec for spec in runner.discover_contracts() if spec.wire_name == "sessions.list")
    generic = runner.load_contract(generic_schema, contract_root=tmp_path)
    calls: list[str] = []

    def render(spec: runner.ContractSpec, **_: object) -> dict[Path, str]:
        calls.append(spec.wire_name)
        return {path: f"artifact {path.name}\n" for path in spec.outputs}

    monkeypatch.setattr(runner, "render_legacy", render)
    monkeypatch.setattr(runner, "render_generic", render)
    monkeypatch.setattr(
        runner,
        "_render_validators",
        lambda spec, roles: {path: f"artifact {path.name}\n" for path in spec.outputs[3:]},
    )
    output = tmp_path / "verification"
    selected = (legacy, generic)
    assert runner.run("write", selected, profile="verification", output_root=output) == 0
    assert calls == ["sessions.list", "sessions.resolve"]
    assert (output / runner.REGISTRATION_OUTPUT.relative_to(runner.ROOT)).read_text() == (
        runner.render_registration_descriptor(selected)
    )
    assert (output / runner.COMPATIBILITY_MANIFEST_OUTPUT.relative_to(runner.ROOT)).read_text() == (
        runner.render_compatibility_manifest(selected)
    )
    calls.clear()
    assert runner.run("check", selected, profile="verification", output_root=output) == 0
    assert calls == ["sessions.list", "sessions.resolve"]


def test_generic_renderer_derives_all_adapter_only_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = _write_schema(
        tmp_path,
        "sessions/sessions-resolve.schema.json",
        _method_schema("sessions.resolve"),
    )
    spec = runner.load_contract(schema, contract_root=tmp_path)

    def fake_run(
        command: list[str],
        *,
        env: dict[str, str],
        purpose: str,
    ) -> None:
        del env, purpose
        output = Path(command[command.index("--output") + 1])
        if "datamodel_code_generator" in command:
            output.write_text("class SessionsResolveRequestFrame: ...\n", encoding="utf-8")
        else:
            output.write_text("export interface SessionsResolveRequestFrame {}\n", encoding="utf-8")

    monkeypatch.setattr(runner, "_run", fake_run)
    # This test synthesizes generator output; version discovery belongs to the
    # same external-tool boundary, not the Python-only rendering contract.
    monkeypatch.setattr(runner, "distribution_version", lambda _: "0.81.0")
    monkeypatch.setattr(runner, "_verify_npm_generator", lambda *args: None)
    monkeypatch.setattr(
        runner,
        "_capture",
        lambda command, env, purpose: "export const validateSessionsResolveRequestFrame = true\n",
    )

    rendered = runner.render_generic(spec)

    assert {path.name for path in rendered} == {
        "sessions_resolve.py",
        "sessions_resolve_metadata.py",
        "sessionsResolve.ts",
        "sessionsResolveValidators.mjs",
        "sessionsResolveValidators.d.mts",
    }
    combined = "\n".join(rendered.values())
    assert "SESSIONS_RESOLVE_METHOD" in combined
    assert '"method-availability"' in combined
    assert "validateSessionsResolveRequestFrame" in combined
    assert all(
        "@generated by scripts/contracts/generate_gateway_contracts.py" in content
        for content in rendered.values()
    )


def test_python_renderer_preserves_optional_non_nullable_semantics(
    tmp_path: Path,
) -> None:
    document = _method_schema("sessions.resolve")
    result_name = "SessionsResolveResult"
    document["$defs"][result_name] = {
        "type": "object",
        "required": ["session_key"],
        "properties": {
            "session_key": {"type": "string"},
            "status": {"type": "string"},
            "model": {"type": ["string", "null"]},
        },
    }
    schema = _write_schema(
        tmp_path,
        "sessions/sessions-resolve.schema.json",
        document,
    )
    spec = runner.load_contract(schema, contract_root=tmp_path)
    generated = (
        "class SessionsResolveResult(BaseModel):\n"
        "    session_key: StrictStr\n"
        "    status: StrictStr | None = None\n"
        "    model: StrictStr | None = None\n"
        "\n"
        "class OtherModel(BaseModel):\n"
        "    status: StrictStr | None = None\n"
    )

    rendered = runner._normalise_optional_non_nullable_defaults(spec, generated)

    assert "    status: StrictStr = None  # type: ignore[assignment]" in rendered
    assert "    model: StrictStr | None = None" in rendered
    assert "class OtherModel(BaseModel):\n    status: StrictStr | None = None" in rendered


def test_python_renderer_keeps_field_alias_metadata_when_tightening_nullability(
    tmp_path: Path,
) -> None:
    document = _method_schema("sessions.resolve")
    result_name = "SessionsResolveResult"
    document["$defs"][result_name] = {
        "type": "object",
        "properties": {"wireStatus": {"type": "string"}},
    }
    schema = _write_schema(
        tmp_path,
        "sessions/sessions-resolve.schema.json",
        document,
    )
    spec = runner.load_contract(schema, contract_root=tmp_path)
    generated = (
        "from pydantic import BaseModel, Field\n\n"
        "class SessionsResolveResult(BaseModel):\n"
        "    status: StrictStr | None = Field(None, alias='wireStatus')\n"
    )

    rendered = runner._normalise_optional_non_nullable_defaults(spec, generated)

    assert (
        "status: StrictStr = Field(None, alias='wireStatus')  # type: ignore[assignment]"
        in rendered
    )


@pytest.mark.parametrize("multiline", [False, True])
def test_python_renderer_keeps_omittable_non_nullable_collection_constraints(
    tmp_path: Path, multiline: bool,
) -> None:
    from pydantic import ValidationError

    document = _method_schema("sessions.resolve")
    document["$defs"]["SessionsResolveResult"] = {
        "type": "object",
        "properties": {"values": {"type": "array", "items": {"type": "string"}, "maxItems": 2}},
    }
    schema = _write_schema(tmp_path, "sessions/sessions-resolve.schema.json", document)
    spec = runner.load_contract(schema, contract_root=tmp_path)
    field = (
        "Field(\n        None,\n        max_length=2,\n    )"
        if multiline else "Field(None, max_length=2)"
    )
    generated = (
        "from pydantic import BaseModel, Field\n\n"
        "class SessionsResolveResult(BaseModel):\n"
        f"    values: list[str] | None = {field}\n"
    )
    rendered = runner._normalise_optional_non_nullable_defaults(spec, generated)
    if multiline:
        assert "list[str] = Field(\n        None,  # type: ignore[arg-type]\n" in rendered
        assert "    )  # type: ignore[assignment]" in rendered
    else:
        assert (
            "list[str] = Field(None, max_length=2)  # type: ignore[assignment, arg-type]"
            in rendered
        )
    namespace: dict[str, Any] = {}
    exec(rendered, namespace)
    model = namespace["SessionsResolveResult"]
    model.model_rebuild(_types_namespace=namespace)
    assert model().model_dump(exclude_unset=True) == {}
    assert model(values=[]).model_dump() == {"values": []}
    with pytest.raises(ValidationError):
        model(values=None)
    with pytest.raises(ValidationError):
        model(values=["one", "two", "three"])


def test_python_renderer_aligns_json_integer_acceptance_with_ajv(
    tmp_path: Path,
) -> None:
    document = _method_schema("sessions.resolve")
    result_name = "SessionsResolveResult"
    document["$defs"][result_name] = {
        "type": "object",
        "properties": {"created_at": {"type": "integer"}},
    }
    schema = _write_schema(
        tmp_path,
        "sessions/sessions-resolve.schema.json",
        document,
    )
    spec = runner.load_contract(schema, contract_root=tmp_path)
    generated = (
        "from typing import Any, Literal\n"
        "from pydantic import (\n"
        "    BaseModel,\n"
        "    StrictInt,\n"
        ")\n\n"
        "class SessionsResolveResult(BaseModel):\n"
        "    created_at: StrictInt\n"
    )

    rendered = runner._normalise_json_number_types(spec, generated)

    assert "_JsonInteger = Annotated[" in rendered
    assert "    int | float," in rendered
    assert "created_at: _JsonInteger" in rendered
    assert "StrictInt" not in rendered


def test_python_number_postprocessor_is_shape_guarded_and_executable(
    tmp_path: Path,
) -> None:
    document = _method_schema("sessions.resolve")
    result_name = "SessionsResolveResult"
    document["$defs"][result_name] = {
        "type": "object",
        "properties": {"score": {"type": "number"}},
    }
    schema = _write_schema(
        tmp_path,
        "sessions/sessions-resolve.schema.json",
        document,
    )
    spec = runner.load_contract(schema, contract_root=tmp_path)
    # Deliberately omit Literal and keep the import block on one line to guard
    # against offset-sensitive source rewriting.
    generated = (
        "from __future__ import annotations\n\n"
        "from typing import Any\n"
        "from pydantic import (\n"
        "    BaseModel,\n"
        "    StrictFloat,\n"
        ")\n\n"
        "class SessionsResolveResult(BaseModel):\n"
        "    score: StrictFloat\n"
    )

    rendered = runner._normalise_json_number_types(spec, generated)
    namespace: dict[str, Any] = {}
    exec(rendered, namespace)
    model = namespace["SessionsResolveResult"]
    model.model_rebuild(_types_namespace=namespace)

    assert model.model_validate({"score": 1}).score == 1
    assert model.model_validate({"score": 1.5}).score == 1.5
    with pytest.raises(ValueError):
        model.model_validate({"score": float("nan")})
    assert "StrictFloat" not in rendered
    assert "BeforeValidator" in rendered


def test_registration_descriptor_exposes_uniform_validation_models() -> None:
    specs = runner.discover_contracts()

    rendered = runner.render_registration_descriptor(specs)
    assert runner.REGISTRATION_OUTPUT.read_text(encoding="utf-8") == rendered

    assert "class GatewayMethodContract:" in rendered
    assert "GATEWAY_METHOD_CONTRACTS: Final[dict[str, GatewayMethodContract]]" in rendered
    assert "GATEWAY_EVENT_CONTRACTS: Final[dict[str, GatewayEventContract]]" in rendered
    for role in ("request", "params", "response", "result"):
        assert f"def {role}_model(self) -> type[Any]:" in rendered
    assert "'sessions.list': GatewayMethodContract(" in rendered
    assert "scope='operator.read'" in rendered
    assert "guest_allowed=True" in rendered
    assert "timeout=None" in rendered
    assert "capability=None" in rendered
    assert "_load_models=_load_sessions_list" in rendered
    assert "SessionsListParams as params" in rendered
    assert "SessionsListResult as result" in rendered


def test_registration_metadata_is_cold_and_loads_only_requested_contracts() -> None:
    # Other tests import generated classes during collection. Start with an
    # isolated module cache, pointing at the checkout being verified.
    probe = dedent("""
        import sys
        from dataclasses import replace

        sys.path.insert(0, sys.argv[1])
        from opensquilla.contracts.generated.v4 import gateway_contract_registry as registry

        def loaded():
            prefix = registry.__package__ + "."
            return {name.removeprefix(prefix) for name in sys.modules
                    if name.startswith(prefix) and name != registry.__name__}

        methods = registry.GATEWAY_METHOD_CONTRACTS
        events = registry.GATEWAY_EVENT_CONTRACTS
        for descriptor in (*methods.values(), *events.values()):
            assert descriptor == replace(descriptor)
            assert descriptor.name in repr(descriptor)
            if isinstance(descriptor, registry.GatewayMethodContract):
                # Omit the unhashable metadata dicts to exercise all remaining fields.
                descriptor = replace(descriptor, timeout=None, capability=None, errors=())
            hash(descriptor)

        assert methods["sessions.list"].scope == "operator.read"
        assert methods["sessions.list"].guest_allowed is True
        assert events["sessions.changed"].frame_model is None
        assert events["conversation.events"].payload_model is None
        assert not loaded(), loaded()

        method = methods["sessions.list"]
        method.ensure_models_loaded()
        assert loaded() == {"sessions_list"}, loaded()
        assert method.result_model.__name__ == "SessionsListResult"
        assert events["sessions.changed"].payload_model is not None
        assert loaded() == {"sessions_list", "sessions_changed"}, loaded()
        assert events["conversation.events"].frame_model is not None
        assert loaded() == {"sessions_list", "sessions_changed", "conversation_events"}, loaded()
    """)
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", probe, str(runner.ROOT / "src")],
        check=True,
        timeout=60,
    )


@pytest.mark.parametrize("invalid_result", [None, object])
def test_method_preflight_checks_result_class_and_caches_only_success(
    monkeypatch: pytest.MonkeyPatch, invalid_result: object,
) -> None:
    from opensquilla.contracts.generated.v4 import sessions_list

    # Render a fresh loader so the test cannot disturb the shared registry cache.
    spec = next(s for s in runner.discover_contracts() if s.wire_name == "sessions.list")
    source = runner.render_registration_descriptor((spec,))
    namespace: dict[str, Any] = {}
    exec(compile(source, "<gateway registry>", "exec", dont_inherit=True), namespace)
    method = namespace["GATEWAY_METHOD_CONTRACTS"][spec.wire_name]
    result = sessions_list.SessionsListResult
    with monkeypatch.context() as patch:
        patch.setattr(sessions_list, "SessionsListResult", invalid_result)
        with pytest.raises(TypeError, match="model class"):
            method.ensure_models_loaded()
    method.ensure_models_loaded()
    monkeypatch.delattr(sessions_list, "SessionsListResult")
    assert method.result_model is result


def test_every_registered_role_resolves_to_its_generated_class() -> None:
    from opensquilla.contracts.generated.v4.gateway_contract_registry import (
        GATEWAY_EVENT_CONTRACTS,
        GATEWAY_METHOD_CONTRACTS,
        GatewayEventContract,
        GatewayMethodContract,
    )

    specs = runner.discover_contracts()
    for kind, registry in (
        ("method", GATEWAY_METHOD_CONTRACTS),
        ("event", GATEWAY_EVENT_CONTRACTS),
    ):
        assert set(registry) == {spec.wire_name for spec in specs if spec.contract_type == kind}
    for spec in specs:
        descriptor: GatewayMethodContract | GatewayEventContract
        if spec.contract_type == "method":
            descriptor = GATEWAY_METHOD_CONTRACTS[spec.wire_name]
            assert descriptor.scope == spec.metadata["scope"]
            assert descriptor.guest_allowed is spec.metadata["guestAllowed"]
            descriptor.ensure_models_loaded()
        else:
            descriptor = GATEWAY_EVENT_CONTRACTS[spec.wire_name]
            unused = "frame_model" if spec.targets[0][0] == "payload" else "payload_model"
            assert getattr(descriptor, unused) is None
        module = f"opensquilla.contracts.generated.v4.{spec.python_stem}"
        for role, definition in spec.targets:
            model = getattr(descriptor, f"{role}_model")
            assert isinstance(model, type)
            assert callable(getattr(model, "model_validate", None))
            assert model is getattr(sys.modules[module], definition), (spec.wire_name, role)


def test_generated_registration_descriptor_is_importable_by_gateway_adapter() -> None:
    from opensquilla.contracts.generated.v4.gateway_contract_registry import (  # type: ignore[import-untyped]
        GATEWAY_METHOD_CONTRACTS,
    )

    descriptor = GATEWAY_METHOD_CONTRACTS["sessions.list"]
    assert descriptor.name == "sessions.list"
    assert descriptor.kind == "query"
    assert descriptor.scope == "operator.read"
    assert descriptor.guest_allowed is True
    assert descriptor.protocol == runner.GATEWAY_PROTOCOL
    assert descriptor.wire_version == 4
    assert descriptor.params_model.__name__ == "SessionsListParams"
    assert descriptor.result_model.__name__ == "SessionsListResult"


@pytest.mark.parametrize("expected_name", ["renamed.py", None])
def test_orphan_reconciliation_handles_contract_rename_and_delete(
    tmp_path: Path,
    expected_name: str | None,
) -> None:
    python_root = tmp_path / "python"
    typescript_root = tmp_path / "typescript"
    python_root.mkdir()
    typescript_root.mkdir()
    orphan = python_root / "old_contract.py"
    orphan.write_text(
        "# @generated by scripts/contracts/generate_gateway_contracts.py; do not edit.\n",
        encoding="utf-8",
    )
    unowned = python_root / "keep_me.py"
    unowned.write_text("# maintained by a human\n", encoding="utf-8")
    expected = (
        frozenset({python_root / expected_name}) if expected_name is not None else frozenset()
    )
    roots = (python_root, typescript_root)

    assert runner.reconcile_orphans(expected, mode="check", roots=roots) == 1
    assert orphan.exists()
    assert unowned.exists()
    assert runner.reconcile_orphans(expected, mode="write", roots=roots) == 0
    assert not orphan.exists()
    assert unowned.exists()


def test_hash_manifest_comparison_is_portable_and_fail_closed(tmp_path: Path) -> None:
    left = tmp_path / "linux.json"
    right = tmp_path / "windows.json"
    manifest: dict[str, Any] = {
        "format": 1,
        "artifacts": {"src/opensquilla/contracts/generated/v4/example.py": "a" * 64},
    }
    left.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    right.write_text(json.dumps(manifest, separators=(",", ":")), encoding="utf-8")
    assert runner.compare_hash_manifests(left, right) == 0

    changed = copy.deepcopy(manifest)
    changed["artifacts"]["src/opensquilla/contracts/generated/v4/example.py"] = "b" * 64
    right.write_text(json.dumps(changed), encoding="utf-8")
    assert runner.compare_hash_manifests(left, right) == 1


@pytest.mark.parametrize(
    "manifest",
    [
        {},
        {"format": True, "artifacts": {"generated/example.py": "a" * 64}},
        {"format": 2, "artifacts": {"generated/example.py": "a" * 64}},
        {"format": 1, "artifacts": {}},
        {"format": 1, "artifacts": {"/absolute.py": "a" * 64}},
        {"format": 1, "artifacts": {"../escape.py": "a" * 64}},
        {"format": 1, "artifacts": {"generated/example.py": "abc123"}},
        {
            "format": 1,
            "artifacts": {"generated/example.py": "a" * 64},
            "unexpected": True,
        },
    ],
)
def test_equal_invalid_hash_manifests_fail_closed(
    tmp_path: Path,
    manifest: dict[str, object],
) -> None:
    left = tmp_path / "linux.json"
    right = tmp_path / "windows.json"
    left.write_text(json.dumps(manifest), encoding="utf-8")
    right.write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(RuntimeError, match="Contract hash manifest"):
        runner.compare_hash_manifests(left, right)


def test_command_resolution_uses_windows_cli_shim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        runner.shutil,
        "which",
        lambda name: "C:/Program Files/nodejs/npm.cmd" if name == "npm" else None,
    )

    assert runner._resolved_command(["npm", "--version"]) == [
        "C:/Program Files/nodejs/npm.cmd",
        "--version",
    ]


def test_generated_writer_disables_platform_newline_translation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "generated.py"
    original_open = Path.open
    observed_newline: list[str | None] = []

    def open_spy(path: Path, *args: Any, **kwargs: Any) -> Any:
        if path == output and args and args[0] == "w":
            observed_newline.append(kwargs.get("newline"))
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_spy)

    runner._write_text_lf(output, "first\nsecond\n")

    assert observed_newline == ["\n"]
    assert output.read_bytes() == b"first\nsecond\n"


def test_sessions_list_legacy_artifacts_remain_byte_exact() -> None:
    specs = runner.discover_contracts()
    sessions_list = next(spec for spec in specs if spec.wire_name == "sessions.list")
    assert sessions_list.uses_legacy_generator is True
    # Historical schema provenance is part of the published contract bytes.
    assert hashlib.sha256(sessions_list.schema.read_bytes()).hexdigest() == (
        "3bad083446fdbaa9c8a17ba701f98e7eafe60b1617532315e5ae49d5c50ac2f3"
    )
    assert sessions_list.document["x-opensquilla-codegen"]["python"]["version"] == "0.75.1"

    expected = {
        "sessions_list.py": "c8442279094b301bd1f903793bd58c091be96da896b9f6a031ee8defcbc042bf",
        "sessions_list_metadata.py": (
            "62dce72764117870a9055bfcfbe90fc02a6ec32be405896f5eba8888f5d4fe4a"
        ),
        "sessionsList.ts": "6dff702e0480fca29be404bfcfe28c3231ccc07ede1289e4b79f5a0170c06819",
    }
    # Freeze every type artifact byte except the separately verified generator
    # provenance line: validator publication must not change the legacy types.
    generator_digest = hashlib.sha256(
        runner.LEGACY_GENERATORS[sessions_list.schema].read_bytes()
        + b"\0"
        + (runner.ROOT / "scripts/contracts/generate_sessions_list_ajv.mjs").read_bytes()
    ).hexdigest()

    def body_digest(content: str) -> str:
        lines = content.splitlines(keepends=True)
        assert lines[2].strip() in {
            f"# generator-sha256: {generator_digest}",
            f"// generator-sha256: {generator_digest}",
        }
        return hashlib.sha256("".join(lines[:2] + lines[3:]).encode("utf-8")).hexdigest()

    assert {
        path.name: body_digest(path.read_text(encoding="utf-8"))
        for path in sessions_list.outputs[:3]
    } == {path.name: expected[path.name] for path in sessions_list.outputs[:3]}
    assert tuple(path.name for path in sessions_list.outputs[3:]) == (
        "sessionsListValidators.mjs",
        "sessionsListValidators.d.mts",
    )
    import os

    if os.environ.get("OPENSQUILLA_RUN_CONTRACT_TOOLCHAIN_INTEGRATION") == "1":
        assert {
            path.name: body_digest(content)
            for path, content in runner.render_legacy(sessions_list).items()
        } == expected
