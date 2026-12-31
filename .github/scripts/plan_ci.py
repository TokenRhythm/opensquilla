#!/usr/bin/env python3
"""Build a deterministic, fail-closed CI suite plan from changed paths."""

from __future__ import annotations

import argparse
import ast
import fnmatch
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path, PurePosixPath
from typing import Any, Final

SCHEMA_VERSION: Final = 1
DEFAULT_CONFIG: Final = Path(".github/ci/suites.v1.json")
DEFAULT_TRUST_POLICY: Final = Path(".github/ci/trust-policy.v1.json")
_WINDOWS_ASSIGNMENTS_CONFIG_KEY: Final = "windows_test_assignments"
_WINDOWS_ASSIGNMENTS_PATH_KEY: Final = "_windows_test_assignments_path"
_LOADED_WINDOWS_ASSIGNMENTS_KEY: Final = "_loaded_windows_test_assignments"
_WINDOWS_PARTITIONS_CONFIG_KEY: Final = "windows_test_partitions"
_WINDOWS_PARTITIONS_PATH_KEY: Final = "_windows_test_partitions_path"
_WINDOWS_GATEWAY_SPLIT_SHARDS: Final[frozenset[str]] = frozenset(
    f"gateway-sqlite-{partition}" for partition in range(9, 12)
)
_MACOS_RECOVERY_TEST_INPUTS_KEY: Final = "macos_recovery_test_inputs"
_MERGE_CRITICAL_INPUTS_KEY: Final = "_merge_critical_inputs"
WINDOWS_PROFILES_SHARDS: Final[tuple[str, ...]] = (
    "profiles-onboarding-flow",
    "profiles-onboarding-first-chat",
    "profiles-profile-consolidation-flow",
    "profiles-primary-repair-accessibility",
    "profiles-profile-import-flow",
    "profiles-desktop-cleanup-flow",
)

_DOC_EXACT: Final = {
    "CHANGELOG.md",
    "CODE_OF_CONDUCT.md",
    "CONTRIBUTING.md",
    "LICENSE",
    "MIGRATION.md",
    "README.md",
    "SECURITY.md",
    "SUPPORT.md",
    "THIRD_PARTY_NOTICES.md",
}
_PYTHON_DEPENDENCY_EXACT: Final = {
    ".python-version",
    "pyproject.toml",
    "uv.lock",
}
_WEBUI_DEPENDENCY_EXACT: Final = {
    "opensquilla-webui/.node-version",
    "opensquilla-webui/package.json",
    "opensquilla-webui/package-lock.json",
}
_ELECTRON_DEPENDENCY_EXACT: Final = {
    "desktop/electron/package.json",
    "desktop/electron/package-lock.json",
}
# These inputs previously triggered the separate NSIS workflow. Keep its native
# acceptance in the canonical plan so required CI cannot pass while it fails.
_WINDOWS_NSIS_INPUTS: Final = (
    ".github/scripts/verify-release-profile-preservation.py",
    ".github/scripts/upgrade_baseline.py",
    "tests/fixtures/upgrade-v054/**",
    "tests/fixtures/upgrade-v058/**",
    "desktop/electron/scripts/nsis/**",
    "desktop/electron/scripts/test-nsis-*.cjs",
    "desktop/electron/scripts/test-nsis-*.mjs",
    "desktop/electron/scripts/*packaged-first-send*.mjs",
    "desktop/electron/scripts/*packaged-retained-interaction*.mjs",
    "desktop/electron/scripts/fixtures/packaged-retained-interaction/**",
    "desktop/electron/scripts/e2e-shutdown-helpers.mjs",
    "desktop/electron/scripts/packaged-smoke-helpers.mjs",
    "desktop/electron/scripts/build-gateway.mjs",
    "desktop/electron/scripts/gateway-integrity.mjs",
    "scripts/release_dependency_inventory.py",
    "scripts/build_wheelhouse_zip.py",
)
# Ordinary dependency changes need install/start smoke coverage. Changes to the
# installer, its verification harness, or historical data handling retain every
# released-uninstaller fault case. Unknown changes still use full_fallback.
_WINDOWS_NSIS_FULL_INPUTS: Final = (
    *_WINDOWS_NSIS_INPUTS,
    "desktop/electron/package.json",
    "desktop/electron/package-lock.json",
    "desktop/electron/electron-builder.*",
    "desktop/electron/scripts/*installer*",
    "desktop/electron/scripts/build-signed-windows.cjs",
    "desktop/electron/src/*update*",
    ".github/scripts/verify-release-windows*",
    "migrations/**",
    "src/opensquilla/migration/**",
    "src/opensquilla/persistence/**",
    "src/opensquilla/recovery/**",
    "src/opensquilla/uninstall/**",
    "src/opensquilla/profile*",
)
_TUI_DEPENDENCY_EXACT: Final = {
    "packages/opensquilla-tui-host/pyproject.toml",
    "src/opensquilla/cli/tui/opentui/package/.bun-version",
    "src/opensquilla/cli/tui/opentui/package/package.json",
    "src/opensquilla/cli/tui/opentui/package/bun.lock",
}
_DEPENDENCY_FILENAMES: Final = {
    ".bun-version",
    ".node-version",
    ".python-version",
    "build.gradle",
    "build.gradle.kts",
    "bun.lock",
    "cargo.lock",
    "cargo.toml",
    "composer.json",
    "composer.lock",
    "conda-lock.yml",
    "conda-lock.yaml",
    "environment.yml",
    "environment.yaml",
    "gemfile",
    "gemfile.lock",
    "go.mod",
    "go.sum",
    "gradle.lockfile",
    "mix.exs",
    "mix.lock",
    "npm-shrinkwrap.json",
    "package-lock.json",
    "package.json",
    "package.resolved",
    "packages.config",
    "packages.lock.json",
    "paket.dependencies",
    "paket.lock",
    "pipfile",
    "pipfile.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "pom.xml",
    "pyproject.toml",
    "setup.cfg",
    "setup.py",
    "uv.lock",
    "yarn.lock",
}
_NODE_DEPENDENCY_FILENAMES: Final = {
    ".node-version",
    "npm-shrinkwrap.json",
    "package-lock.json",
    "package.json",
    "pnpm-lock.yaml",
    "yarn.lock",
}
_TUI_DEPENDENCY_FILENAMES: Final = _NODE_DEPENDENCY_FILENAMES | {
    ".bun-version",
    "bun.lock",
}
_TUI_HOST_COMPANION_TEST: Final = "tests/test_packaging/test_tui_host_companion.py"
_GATEWAY_CONTRACT_PREFIXES: Final = (
    "contracts/gateway/v4/",
    "opensquilla-webui/src/contracts/generated/v4/",
    "scripts/contracts/",
    "src/opensquilla/contracts/generated/v4/",
    "tests/contracts/",
    "tests/fixtures/contracts/gateway/v4/",
)
_WEBUI_ARCHITECTURE_TEST_TARGETS: Final = frozenset(
    {
        "tests/test_ci/test_architecture_import_contracts.py",
        "tests/test_ci/test_rpc_architecture_contracts.py",
    }
)
_WEBUI_BOUNDARY_PREFIXES: Final = (
    "opensquilla-webui/scripts/lib/",
    "opensquilla-webui/src/adapters/gateway/",
    "opensquilla-webui/src/contracts/",
    "opensquilla-webui/src/modules/",
    "opensquilla-webui/src/platform/",
    "opensquilla-webui/src/types/",
    "src/opensquilla/contracts/",
    "src/opensquilla/gateway/adapters/",
)
_WEBUI_BOUNDARY_EXACT: Final = frozenset(
    {
        "opensquilla-webui/scripts/check-architecture.mjs",
        "opensquilla-webui/src/lib/rpc.ts",
        "opensquilla-webui/src/main.ts",
        "opensquilla-webui/src/stores/rpc.ts",
        "src/opensquilla/application/artifact_workbench.py",
    }
)
_SKILL_HUB_TESTS: Final = frozenset(
    {
        "tests/test_skills_manifest.py",
        "tests/test_skills_bundled_baseline.py",
        "tests/test_skills_hot_reload.py",
        "tests/test_skill_catalog_projection.py",
        "tests/test_gateway/test_rpc_commands.py",
        "tests/test_migration/test_legacy_config_fixtures.py",
        "tests/test_skills/test_catalog_upgrade_retirement.py",
        "tests/unit/cli/tui/test_opentui_completion_catalog.py",
        "tests/test_skills_loader_namespaces.py",
        "tests/test_skills_tree.py",
        "tests/test_skills_hub_archive.py",
        "tests/test_skills_hub_clawhub.py",
        "tests/test_skills_hub_github.py",
        "tests/test_skills_hub_router.py",
        "tests/test_skills_hub_source.py",
        "tests/test_skills_hub_installer_security.py",
        "tests/test_skills_hub_lockfile_contract.py",
        "tests/test_skills_hub_doctor.py",
        "tests/test_skills_hash_consumers.py",
        "tests/test_engine/test_skill_install_turn.py",
        "tests/test_engine/test_skill_install_settlement.py",
        "tests/test_gateway/test_skill_install_status.py",
        "tests/test_skills/test_hub_install_operations.py",
        "tests/test_skills/test_install_operation_io.py",
        "tests/test_skills/test_staging_io_worker.py",
        "tests/test_skill_install_source.py",
        "tests/test_skills_hub_streaming.py",
        "tests/test_skills_hub_streaming_faults.py",
        "tests/test_skills/test_hub_management_service.py",
        "tests/test_skills/test_hub_rollback_serialization.py",
        "tests/test_skills/test_hub_scanner.py",
        "tests/test_skills/test_hub_transaction_recovery.py",
        "tests/test_skills/test_hub_transaction_process_gates.py",
        "tests/test_gateway/test_rpc_skills_install_visibility.py",
        "tests/test_gateway/test_rpc_skills_exact_identity.py",
        "tests/test_gateway/test_rpc_skills_reload.py",
        "tests/test_gateway/test_skill_catalog_adapter.py",
        "tests/test_gateway/test_skill_catalog_application.py",
        "tests/test_gateway/test_skill_management_adapter.py",
        "tests/test_gateway/test_skill_management_application.py",
        "tests/test_gateway/test_skill_management_service_injection.py",
        "tests/test_tools/test_skill_view_resources.py",
        "tests/test_scripts/test_bench_skill_integrity.py",
        "tests/test_cli/test_cli_product_completeness.py",
        "tests/test_cli/test_skills_doctor_cmd.py",
        "tests/test_cli/test_skills_gateway_fallback.py",
        "tests/test_cli/test_skills_search_cmd.py",
        "tests/test_engine/turn_runner/test_provider_and_tools_stage_unit.py",
    }
)
_SKILL_HUB_SOURCE_EXACT: Final = frozenset(
    {
        "src/opensquilla/cli/gateway_client.py",
        "src/opensquilla/cli/main.py",
        "src/opensquilla/cli/skills_cmd.py",
        "src/opensquilla/application/skill_catalog.py",
        "src/opensquilla/application/skill_management.py",
        "src/opensquilla/engine/runtime.py",
        "src/opensquilla/engine/agent.py",
        "src/opensquilla/application/skill_source.py",
        "src/opensquilla/gateway/app.py",
        "src/opensquilla/gateway/adapters/skill_catalog.py",
        "src/opensquilla/gateway/adapters/skill_catalog_contract.py",
        "src/opensquilla/gateway/adapters/skill_management.py",
        "src/opensquilla/gateway/adapters/skill_management_contract.py",
        "src/opensquilla/gateway/boot.py",
        "src/opensquilla/gateway/config.py",
        "src/opensquilla/gateway/protocol.py",
        "src/opensquilla/gateway/rpc/__init__.py",
        "src/opensquilla/gateway/rpc/registry.py",
        "src/opensquilla/gateway/rpc_skills.py",
        "src/opensquilla/gateway/scopes.py",
        "src/opensquilla/gateway/websocket.py",
        "src/opensquilla/tools/builtin/skill_tools.py",
        "src/opensquilla/tools/policy_config.py",
        "src/opensquilla/tools/registry.py",
        "src/opensquilla/tools/types.py",
    }
)
_SKILL_HUB_TEST_PREFIXES: Final = (
    "tests/test_cli/test_skills_",
    "tests/test_gateway/test_rpc_skills_",
    "tests/test_gateway/test_skill_catalog_",
    "tests/test_gateway/test_skill_management_",
    "tests/test_skills/test_hub_",
    "tests/test_skills/test_loader_",
    "tests/test_skills_hub_",
    "tests/test_skills_loader_",
)
_WINDOWS_NATIVE_WRITE_VIEW_INPUTS: Final = frozenset(
    {
        ".github/scripts/verify-windows-native-write-view.mjs",
        ".github/scripts/native-audit-write-view.py",
        "tests/test_ci/test_windows_signed_update_audit.py",
    }
)
_NONCRITICAL_CI_SCRIPT_TARGETS: Final[dict[str, tuple[str, ...]]] = {
    ".github/scripts/build_windows_test_durations.py": (
        "tests/test_ci/test_windows_duration_governance.py",
    ),
    ".github/scripts/desktop_fault_injection.py": ("tests/test_ci/test_workflows.py",),
    ".github/scripts/issue_link_sync.py": ("tests/test_github_issue_link_sync.py",),
    ".github/scripts/validate-pr-target-branch.sh": ("tests/test_ci/test_workflows.py",),
    ".github/scripts/validate_pr_body.py": ("tests/test_ci/test_pr_body_lint.py",),
    ".github/scripts/prestage-release-to-oss.sh": (
        "tests/test_scripts/test_prestage_release_to_oss.py",
    ),
    ".github/scripts/mirror-windows-test-to-oss.py": (
        "tests/test_scripts/test_mirror_windows_test_to_oss.py",
    ),
    ".github/scripts/release_signing_preflight.py": (
        "tests/test_ci/test_release_signing_preflight.py",
    ),
    ".github/scripts/release_protocol_preflight.py": (
        "tests/test_ci/test_release_signing_preflight.py",
    ),
    ".github/scripts/verify-windows-signatures.ps1": (
        "tests/test_ci/test_windows_signatures.py",
    ),
    ".github/scripts/verify-release-macos-real-update.sh": (
        "tests/test_ci/test_upgrade_baselines.py",
        "tests/test_release_consistency.py",
    ),
    ".github/scripts/verify-release-macos-upgrade.sh": (
        "tests/test_ci/test_upgrade_baselines.py",
        "tests/test_release_consistency.py",
    ),
    ".github/scripts/verify-release-profile-preservation.py": (
        "tests/test_release_consistency.py",
        "tests/test_ci/test_upgrade_baselines.py",
    ),
    ".github/scripts/upgrade_baseline.py": ("tests/test_ci/test_upgrade_baselines.py",),
    ".github/scripts/verify-packaged-v054-upgrade.py": ("tests/test_ci/test_upgrade_baselines.py",),
    "scripts/build_v054_upgrade_fixture.py": ("tests/test_ci/test_upgrade_baselines.py",),
    "tests/fixtures/upgrade-v054/sessions.sql": ("tests/test_ci/test_upgrade_baselines.py",),
    "tests/fixtures/upgrade-v054/manifest.json": ("tests/test_ci/test_upgrade_baselines.py",),
    "scripts/build_v058_upgrade_fixture.py": ("tests/test_ci/test_upgrade_baselines.py",),
    "tests/fixtures/upgrade-v058/sessions.delta.sql": ("tests/test_ci/test_upgrade_baselines.py",),
    "tests/fixtures/upgrade-v058/manifest.json": ("tests/test_ci/test_upgrade_baselines.py",),
    ".github/scripts/verify-release-windows-upgrade.ps1": (
        "tests/test_ci/test_upgrade_baselines.py",
        "tests/test_ci/test_windows_signed_update_audit.py",
        "tests/test_release_consistency.py",
    ),
    ".github/scripts/verify-release-windows-signed-update.ps1": (
        "tests/test_ci/test_windows_signed_update_audit.py",
    ),
    ".github/scripts/verify-windows-native-write-view.mjs": (
        "tests/test_ci/test_windows_signed_update_audit.py",
    ),
    ".github/scripts/native-audit-write-view.py": (
        "tests/test_ci/test_windows_signed_update_audit.py",
    ),
    ".github/scripts/verify_desktop_slim_size.py": (
        "tests/test_scripts/test_verify_desktop_slim_size.py",
    ),
}
_PACKAGING_EXACT: Final = {
    "README.release.md",
    "RELEASES.md",
    "install.ps1",
    "install.sh",
    "start.ps1",
    "start.sh",
    "scripts/build_wheelhouse_zip.py",
    "scripts/install_source.ps1",
    "scripts/install_source.sh",
}
_MANAGED_TOOLCHAIN_EXACT: Final = {
    "scripts/validate_managed_toolchain_artifacts.py",
    "scripts/validate_managed_toolchain_artifacts_stdlib.py",
    "src/opensquilla/skills/runtime_env.py",
    "tests/test_skills/test_managed_toolchains.py",
}
_MANAGED_TOOLCHAIN_SHARED_TARGETS: Final = {
    "tests/test_skills/test_managed_toolchains.py",
    "tests/test_skills/test_toolchain_runtime_integration.py",
    "tests/test_skills/test_toolchain_state_scope.py",
}
_MANAGED_TOOLCHAIN_TEST_PREFIXES: Final = (
    "tests/test_skills/test_toolchain_",
)
_PYTHON_TARGET_RULES: Final[tuple[tuple[tuple[str, ...], tuple[str, ...]], ...]] = (
    (
        ("src/opensquilla/provider/", "src/opensquilla/router_tiers.py"),
        (
            "tests/test_*router*.py",
            "tests/test_cross_provider_tiers.py",
            "tests/test_provider",
            "tests/test_provider*.py",
        ),
    ),
    (
        ("src/opensquilla/gateway/",),
        (
            "tests/functional/test_gateway_*_e2e.py",
            "tests/test_gateway",
            "tests/test_gateway*.py",
        ),
    ),
    (("src/opensquilla/channels/",), ("tests/test_channels",)),
    (
        ("src/opensquilla/memory/",),
        ("tests/test_memory", "tests/test_memory*.py"),
    ),
    (("src/opensquilla/scheduler/",), ("tests/test_scheduler",)),
    (
        ("src/opensquilla/skills/",),
        ("tests/test_skills", "tests/test_skills*.py"),
    ),
    (
        ("src/opensquilla/cli/",),
        ("tests/integration/cli", "tests/test_cli"),
    ),
    (("src/opensquilla/identity/",), ("tests/test_identity",)),
    (
        ("src/opensquilla/mcp/", "src/opensquilla/mcp_server/"),
        ("tests/test_mcp", "tests/test_mcp_server"),
    ),
    (("src/opensquilla/health/",), ("tests/test_health",)),
    (("src/opensquilla/observability/",), ("tests/test_observability",)),
    (("src/opensquilla/search/",), ("tests/test_search",)),
    (("src/opensquilla/onboarding/",), ("tests/test_onboarding",)),
)
_FIXED_PLATFORM_MATRIX: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "dependency-audit": (("ubuntu-latest", "default"),),
    "workflow-lint": (("ubuntu-latest", "default"),),
    "readme-locale": (("ubuntu-latest", "default"),),
    "frontend-artifact": (("ubuntu-latest", "artifact"),),
    "frontend-validation": (
        ("ubuntu-latest", "validation"),
        *(("ubuntu-latest", f"unit-{shard}") for shard in range(1, 5)),
        ("ubuntu-latest", "contract-production"),
        ("ubuntu-latest", "contract-verification"),
        ("windows-latest", "contract-production"),
        ("windows-latest", "contract-verification"),
        ("ubuntu-latest", "contract-compare"),
    ),
    "wheel-webui-roundtrip": (("ubuntu-latest", "package"),),
    "webui-chat-recovery": (
        *(("ubuntu-22.04", f"general-{shard}") for shard in range(1, 5)),
        ("ubuntu-22.04", "clipboard"),
        ("ubuntu-22.04", "virtualization"),
    ),
    "webui-capacity": (("ubuntu-22.04", "chromium-capacity"),),
    "tui": (("ubuntu-latest", "default"),),
    "desktop-static": (("ubuntu-latest", "default"),),
    "desktop-recovery-e2e": (
        *((os_name, f"native-{probe}")
          for os_name in ("ubuntu-latest", "macos-latest", "windows-latest")
          for probe in ("pty", "mcp", "frozen")),
        ("ubuntu-latest", "native-docker"),
    ),
    "python-targeted": (("ubuntu-latest", "targeted"),),
    "python-stress": (("ubuntu-latest", "stress"),),
    "macos-recovery": (("macos-latest", "recovery"),),
    "release-packaging": (("ubuntu-latest", "default"),),
    "windows-nsis-regression": (
        ("windows-2022", "build"),
        ("windows-2022", "windows-webui-build"),
        ("windows-2022", "windows-package-contracts"),
        *(("windows-2022", f"packaged-security-{check}")
          for check in ("dependency-audit", "gateway-smoke", "first-interaction")),
        ("windows-2022", "wheelhouse-core"),
        ("windows-2022", "wheelhouse-recommended"),
        *(("windows-2022", f"candidate-{probe}")
          for probe in ("startup-compat-gateway", "startup-compat-desktop",
                        "ownership", "migration", "session")),
    ),
    "skill-hub": (
        ("ubuntu-latest", "default"),
        ("macos-latest", "default"),
        ("windows-latest", "default"),
    ),
    "managed-toolchain": (
        *((os_name, f"{platform_name}-{component}")
          for os_name, platform_name in (
              ("ubuntu-24.04", "linux-x64"),
              ("ubuntu-24.04-arm", "linux-arm64"),
              ("macos-15", "darwin-arm64"),
              ("macos-15-intel", "darwin-x64"),
              ("windows-2022", "windows-x64"),
          ) for component in ("paper-tex", "media-ffmpeg")),
        ("ubuntu-24.04", "linux-musl-x64-paper-tex"),
    ),
}


class PlanError(ValueError):
    """The suite contract or planner input is invalid."""


def _managed_toolchain_targets(path: str) -> set[str] | None:
    """Return targeted tests when *path* belongs to the managed-toolchain domain."""

    targets: set[str] | None = None
    if (
        path in _MANAGED_TOOLCHAIN_EXACT
        or path.startswith("src/opensquilla/skills/toolchains/")
        or path.startswith(_MANAGED_TOOLCHAIN_TEST_PREFIXES)
    ):
        targets = set(_MANAGED_TOOLCHAIN_SHARED_TARGETS)
    if targets is not None and path.startswith("tests/"):
        targets.add(path)
    return targets


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


def canonical_json(value: object) -> str:
    """Return one-line canonical JSON suitable for artifacts and digests."""

    return _canonical_bytes(value).decode("utf-8") + "\n"


def _require_string_list(value: object, label: str) -> list[str]:
    if not isinstance(value, list) or not all(
        isinstance(item, str) and item for item in value
    ):
        raise PlanError(f"{label} must be a list of non-empty strings")
    if len(value) != len(set(value)):
        raise PlanError(f"{label} contains duplicates")
    return list(value)


def _load_merge_critical_inputs(repo: Path) -> frozenset[str]:
    """Load the exact paths that may change merge-critical CI decisions."""

    path = repo / DEFAULT_TRUST_POLICY
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PlanError(f"cannot read CI trust policy {path}: {exc}") from exc
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise PlanError("unsupported CI trust policy schema")
    raw_inputs = _require_string_list(
        value.get("merge_critical_inputs"), "merge_critical_inputs"
    )
    inputs: set[str] = set()
    for raw_path in raw_inputs:
        candidate = PurePosixPath(raw_path)
        if (
            "\\" in raw_path
            or candidate.is_absolute()
            or candidate.as_posix() != raw_path
            or not raw_path.startswith(".github/")
            or ".." in candidate.parts
            or any(token in raw_path for token in ("*", "?", "["))
        ):
            raise PlanError(f"invalid merge-critical CI input: {raw_path!r}")
        inputs.add(raw_path)
    trust_policy_path = DEFAULT_TRUST_POLICY.as_posix()
    if trust_policy_path not in inputs:
        raise PlanError("CI trust policy must include itself as a merge-critical input")
    return frozenset(inputs)


def _load_windows_test_assignments(
    path: Path, *, allowed_shards: set[str]
) -> dict[str, str]:
    """Load the governed exact test-to-shard map used by Windows CI."""

    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PlanError(f"cannot read Windows test assignments {path}: {exc}") from exc
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise PlanError("unsupported Windows test assignment schema")
    baseline = value.get("baseline_assignments")
    if not isinstance(baseline, dict) or set(baseline) != allowed_shards:
        raise PlanError(
            "Windows test assignments must define every configured shard exactly once"
        )

    assignments: dict[str, str] = {}
    for shard, raw_paths in baseline.items():
        paths = _require_string_list(raw_paths, f"Windows shard {shard!r} assignments")
        for test_path in paths:
            candidate = PurePosixPath(test_path)
            if (
                candidate.as_posix() != test_path
                or not test_path.startswith("tests/")
                or not candidate.name.startswith("test_")
                or candidate.suffix != ".py"
            ):
                raise PlanError(f"invalid Windows test assignment path: {test_path!r}")
            if test_path in assignments:
                raise PlanError(f"duplicate Windows test assignment: {test_path}")
            assignments[test_path] = str(shard)

    overrides = value.get("overrides", [])
    if not isinstance(overrides, list):
        raise PlanError("Windows test assignment overrides must be a list")
    seen_overrides: set[str] = set()
    for raw_override in overrides:
        if not isinstance(raw_override, dict):
            raise PlanError("Windows test assignment override must be an object")
        test_path = raw_override.get("path")
        from_shard = raw_override.get("from")
        to_shard = raw_override.get("to")
        if not isinstance(test_path, str) or test_path in seen_overrides:
            raise PlanError("Windows test assignment override path is invalid or duplicated")
        if assignments.get(test_path) != from_shard:
            raise PlanError(f"Windows test assignment override source drifted: {test_path}")
        if to_shard not in allowed_shards or to_shard == from_shard:
            raise PlanError(f"Windows test assignment override target is invalid: {test_path}")
        assignments[test_path] = str(to_shard)
        seen_overrides.add(test_path)
    return assignments


def _load_windows_test_partitions(
    path: Path, *, assignments: Mapping[str, str], allowed_shards: set[str]
) -> dict[str, str]:
    """Map governed family ownership to the physical Windows execution cells."""

    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PlanError(f"cannot read Windows test partitions {path}: {exc}") from exc
    if not isinstance(value, dict) or value.get("schema_version") != 1:
        raise PlanError("unsupported Windows test partition schema")
    partitions = value.get("partitions")
    shared_shards = allowed_shards - _WINDOWS_GATEWAY_SPLIT_SHARDS
    if not isinstance(partitions, dict) or set(partitions) != shared_shards:
        raise PlanError("Windows test partitions must define every shared shard exactly once")
    physical: dict[str, str] = {}
    for shard, raw_paths in partitions.items():
        paths = _require_string_list(raw_paths, f"Windows partition {shard!r}")
        if paths != sorted(set(paths)):
            raise PlanError(f"Windows partition paths must be unique and sorted: {shard}")
        for test_path in paths:
            candidate = PurePosixPath(test_path)
            if (
                candidate.as_posix() != test_path
                or not test_path.startswith("tests/")
                or not candidate.name.startswith("test_")
                or candidate.suffix != ".py"
                or ".." in candidate.parts
                or "\\" in test_path
            ):
                raise PlanError(f"invalid Windows test partition path: {test_path!r}")
            if test_path in physical:
                raise PlanError(f"duplicate Windows test partition: {test_path}")
            family = assignments.get(test_path)
            if family is not None and shard.rsplit("-", 1)[0] != family:
                raise PlanError(f"Windows test partition changed family ownership: {test_path}")
            physical[test_path] = str(shard)
    overrides = value.get("windows_overrides")
    if (
        not _WINDOWS_GATEWAY_SPLIT_SHARDS <= allowed_shards
        or not isinstance(overrides, dict)
        or set(overrides) != _WINDOWS_GATEWAY_SPLIT_SHARDS
    ):
        raise PlanError("Windows overrides must define gateway-sqlite-9 through 11 exactly once")
    moved: set[str] = set()
    for shard, raw_paths in overrides.items():
        paths = _require_string_list(raw_paths, f"Windows override {shard!r}")
        if paths != sorted(set(paths)):
            raise PlanError(f"Windows override paths must be unique and sorted: {shard}")
        for test_path in paths:
            if test_path in moved:
                raise PlanError(f"duplicate Windows override: {test_path}")
            if physical.get(test_path) != "gateway-sqlite-5":
                raise PlanError(
                    f"Windows override must retain gateway-sqlite-5 ownership: {test_path}"
                )
            moved.add(test_path)
            physical[test_path] = shard
    partitions_by_family: dict[str, list[str]] = {}
    # Keep the shared fallback stable: only explicitly reviewed files move.
    for shard in sorted(shared_shards):
        partitions_by_family.setdefault(shard.rsplit("-", 1)[0], []).append(shard)
    return {
        test_path: physical.get(test_path)
        or partitions_by_family[family][
            int(hashlib.sha256(test_path.encode("utf-8")).hexdigest(), 16)
            % len(partitions_by_family[family])
        ]
        for test_path, family in assignments.items()
    }


def load_config(path: Path, *, repo: Path | None = None) -> dict[str, Any]:
    """Load and validate the v1 suite contract."""

    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PlanError(f"cannot read suite contract {path}: {exc}") from exc
    if not isinstance(value, dict) or value.get("schema_version") != SCHEMA_VERSION:
        raise PlanError("unsupported CI suite contract schema")
    suites = value.get("suites")
    if not isinstance(suites, dict) or not suites:
        raise PlanError("suite contract must define suites")
    for suite_id, raw_suite in suites.items():
        if not isinstance(suite_id, str) or not suite_id:
            raise PlanError("suite IDs must be non-empty strings")
        if not isinstance(raw_suite, dict):
            raise PlanError(f"suite {suite_id!r} must be an object")
        _require_string_list(
            raw_suite.get("execution_inputs"), f"suite {suite_id!r} execution_inputs"
        )

    known = set(suites)
    for label in ("baseline_suites", "full_suites"):
        suite_ids = _require_string_list(value.get(label), label)
        unknown = sorted(set(suite_ids) - known)
        if unknown:
            raise PlanError(f"{label} contains unknown suites: {', '.join(unknown)}")

    matrix = value.get("full_desktop_matrix")
    if not isinstance(matrix, list) or not matrix:
        raise PlanError("full_desktop_matrix must be a non-empty list")
    seen_cells: set[tuple[str, str]] = set()
    for cell in matrix:
        if not isinstance(cell, dict) or set(cell) != {"os", "shard"}:
            raise PlanError("desktop matrix cells must contain only os and shard")
        os_name = cell.get("os")
        shard = cell.get("shard")
        if not isinstance(os_name, str) or not isinstance(shard, str):
            raise PlanError("desktop matrix os and shard must be strings")
        key = (os_name, shard)
        if key in seen_cells:
            raise PlanError("full_desktop_matrix contains duplicate cells")
        seen_cells.add(key)
    split_profiles = {("windows-latest", shard) for shard in WINDOWS_PROFILES_SHARDS}
    if ("windows-latest", "profiles") in seen_cells:
        if not split_profiles <= seen_cells:
            raise PlanError("Windows profiles owner requires all six independent flow cells")
    elif split_profiles & seen_cells:
        raise PlanError("Windows profiles flow cells require their browser/router owner")

    python_families = _require_string_list(
        value.get("python_shard_families"), "python_shard_families"
    )
    if not python_families or len(set(python_families)) != len(python_families):
        raise PlanError("python_shard_families must contain unique responsibility families")
    python_matrix = value.get("full_python_matrix")
    if not isinstance(python_matrix, dict) or set(python_matrix) != {
        "ubuntu",
        "windows",
    }:
        raise PlanError("full_python_matrix must define ubuntu and windows")
    for platform_name in ("ubuntu", "windows"):
        shards = _require_string_list(
            python_matrix.get(platform_name),
            f"full_python_matrix {platform_name}",
        )
        if not shards:
            raise PlanError(f"full_python_matrix {platform_name} must not be empty")
        if len(set(shards)) != len(shards):
            raise PlanError(f"full_python_matrix {platform_name} contains duplicate cells")
        by_family: dict[str, set[int]] = {family: set() for family in python_families}
        for shard in shards:
            family, separator, partition = shard.rpartition("-")
            if (
                not separator or family not in by_family or not partition.isdecimal()
                or partition.startswith("0")
            ):
                raise PlanError(f"invalid physical Python shard: {shard!r}")
            by_family[family].add(int(partition))
        if any(
            not partitions or partitions != set(range(1, len(partitions) + 1))
            for partitions in by_family.values()
        ):
            raise PlanError(
                f"full_python_matrix {platform_name} must partition every responsibility family"
            )
    ubuntu_shards = set(python_matrix["ubuntu"])
    if (
        ubuntu_shards & _WINDOWS_GATEWAY_SPLIT_SHARDS
        or set(python_matrix["windows"]) != ubuntu_shards | _WINDOWS_GATEWAY_SPLIT_SHARDS
    ):
        raise PlanError("full_python_matrix must retain the three Windows-only Gateway partitions")

    assignments_path = value.get(_WINDOWS_ASSIGNMENTS_CONFIG_KEY)
    if (
        not isinstance(assignments_path, str)
        or not assignments_path
        or PurePosixPath(assignments_path).is_absolute()
        or PurePosixPath(assignments_path).as_posix() != assignments_path
        or ".." in PurePosixPath(assignments_path).parts
    ):
        raise PlanError(
            f"{_WINDOWS_ASSIGNMENTS_CONFIG_KEY} must be a normalized repository-relative path"
        )
    if repo is not None:
        value[_MERGE_CRITICAL_INPUTS_KEY] = _load_merge_critical_inputs(repo.resolve())
        # Parsing is intentionally lazy. Digest-only and source-only planning
        # does not need the test assignment payload; exact test planning does.
        value[_WINDOWS_ASSIGNMENTS_PATH_KEY] = repo.resolve() / assignments_path

    partitions_path = value.get(_WINDOWS_PARTITIONS_CONFIG_KEY)
    if (
        not isinstance(partitions_path, str)
        or not partitions_path
        or PurePosixPath(partitions_path).is_absolute()
        or PurePosixPath(partitions_path).as_posix() != partitions_path
        or ".." in PurePosixPath(partitions_path).parts
    ):
        raise PlanError(
            f"{_WINDOWS_PARTITIONS_CONFIG_KEY} must be a normalized repository-relative path"
        )
    if repo is not None:
        value[_WINDOWS_PARTITIONS_PATH_KEY] = repo.resolve() / partitions_path

    macos_recovery_inputs = _require_string_list(
        value.get(_MACOS_RECOVERY_TEST_INPUTS_KEY),
        _MACOS_RECOVERY_TEST_INPUTS_KEY,
    )
    for pattern in macos_recovery_inputs:
        candidate = PurePosixPath(pattern)
        if (
            "\\" in pattern
            or candidate.is_absolute()
            or candidate.as_posix() != pattern
            or not pattern.startswith("tests/")
            or ".." in candidate.parts
        ):
            raise PlanError(
                f"invalid {_MACOS_RECOVERY_TEST_INPUTS_KEY} pattern: {pattern!r}"
            )
    macos_recovery_suite = suites.get("macos-recovery")
    if not isinstance(macos_recovery_suite, Mapping):
        raise PlanError("suite 'macos-recovery' must be configured")
    missing_digest_inputs = sorted(
        set(macos_recovery_inputs)
        - set(macos_recovery_suite["execution_inputs"])
    )
    if missing_digest_inputs:
        raise PlanError(
            f"{_MACOS_RECOVERY_TEST_INPUTS_KEY} must be covered by the "
            "macos-recovery execution digest: "
            + ", ".join(missing_digest_inputs)
        )

    groups = value.get("desktop_groups")
    if not isinstance(groups, dict) or set(groups) != {
        "profiles",
        "ownership",
        "workbench",
    }:
        raise PlanError("desktop_groups must define profiles, ownership, and workbench")
    for group, raw_group in groups.items():
        if not isinstance(raw_group, dict):
            raise PlanError(f"desktop group {group!r} must be an object")
        _require_string_list(raw_group.get("keywords"), f"desktop group {group!r} keywords")
        _require_string_list(
            raw_group.get("path_patterns"),
            f"desktop group {group!r} path_patterns",
        )
    if repo is not None:
        _validate_execution_input_patterns(value, repo.resolve())
    return value


def _normalize_changed_paths(paths: Iterable[str]) -> tuple[list[str], bool]:
    normalized: set[str] = set()
    invalid = False
    for raw in paths:
        value = raw.rstrip("\r\n")
        if not value:
            continue
        candidate = PurePosixPath(value)
        if (
            "\\" in value
            or candidate.is_absolute()
            or value != candidate.as_posix()
            or any(part in {"", ".", ".."} for part in candidate.parts)
        ):
            invalid = True
            continue
        normalized.add(value)
    return sorted(normalized), invalid


def _is_docs(path: str) -> bool:
    if path in _PACKAGING_EXACT:
        return False
    name = PurePosixPath(path).name
    return (
        path.startswith("docs/")
        or path.startswith(".github/ISSUE_TEMPLATE/")
        or path == ".github/pull_request_template.md"
        or path in _DOC_EXACT
        or (name.startswith("README.") and name.endswith(".md") and "/" not in path)
    )


def _dependency_domain(path: str) -> str | None:
    """Return the registered dependency ecosystem for *path*, if any."""

    if path in _PYTHON_DEPENDENCY_EXACT:
        return "python"
    if path in _WEBUI_DEPENDENCY_EXACT:
        return "webui"
    if path in _ELECTRON_DEPENDENCY_EXACT:
        return "electron"
    if path in _TUI_DEPENDENCY_EXACT:
        return "tui"

    name = PurePosixPath(path).name
    if path.startswith("opensquilla-webui/") and name in _NODE_DEPENDENCY_FILENAMES:
        return "webui"
    if path.startswith("desktop/electron/") and name in _NODE_DEPENDENCY_FILENAMES:
        return "electron"
    if path.startswith(
        (
            "packages/opensquilla-tui-host/",
            "src/opensquilla/cli/tui/opentui/",
        )
    ) and name in _TUI_DEPENDENCY_FILENAMES:
        return "tui"
    return None


def _is_dependency(path: str) -> bool:
    """Return whether *path* looks like a dependency manifest or lockfile."""

    name = PurePosixPath(path).name
    lowered = name.casefold()
    return (
        lowered in _DEPENDENCY_FILENAMES
        or lowered.endswith((".lock", ".lockfile"))
        or lowered.startswith("requirements")
        and lowered.endswith((".in", ".txt"))
        or lowered.endswith((".csproj", ".fsproj", ".vbproj"))
    )


def _is_gateway_contract_input(path: str) -> bool:
    return path.startswith(_GATEWAY_CONTRACT_PREFIXES)


def _is_webui_boundary_input(path: str) -> bool:
    return (
        path in _WEBUI_BOUNDARY_EXACT
        or path.startswith(_WEBUI_BOUNDARY_PREFIXES)
        or _is_gateway_contract_input(path)
    )


def _is_skill_hub_input(path: str) -> bool:
    return (
        path.startswith("src/opensquilla/skills/")
        or path in _SKILL_HUB_SOURCE_EXACT
        or path in _SKILL_HUB_TESTS
        or path.startswith(_SKILL_HUB_TEST_PREFIXES)
    )


def _is_windows_retained_interaction_input(path: str) -> bool:
    return path in {
        "desktop/electron/scripts/test-packaged-retained-interaction.mjs",
        "desktop/electron/scripts/test-packaged-retained-interaction-contract.mjs",
    } or path.startswith("desktop/electron/scripts/fixtures/packaged-retained-interaction/")


def _is_windows_cached_handoff_input(path: str) -> bool:
    return path == "desktop/electron/scripts/test-packaged-cached-handoff-contract.mjs" or (
        path.startswith("desktop/electron/scripts/fixtures/packaged-cached-handoff/")
    )


def _os_scope(path: str) -> set[str]:
    # These neutral-named helpers belong to the signed Windows native audit.
    # Their portable Node contract also runs in the Linux desktop-static lane.
    if _is_windows_retained_interaction_input(path) or _is_windows_cached_handoff_input(path):
        return {"windows-latest"}
    lowered = f"/{path.casefold()}"
    scopes: set[str] = set()
    if path.endswith(".ps1") or any(
        token in lowered
        for token in (
            "/windows/", "/windows-", "_windows", "windows_", "/win32/", "-windows"
        )
    ):
        scopes.add("windows-latest")
    if any(
        token in lowered
        for token in ("/macos/", "_macos", "macos_", "/darwin/", "-macos", ".plist")
    ):
        scopes.add("macos-latest")
    if any(
        token in lowered
        for token in ("/linux/", "_linux", "linux_", "-linux", "service-units/")
    ):
        scopes.add("ubuntu-latest")
    return scopes


def _add_os_reason_codes(scopes: set[str], reasons: set[str]) -> None:
    labels = {
        "ubuntu-latest": "linux_specific_changed",
        "macos-latest": "macos_specific_changed",
        "windows-latest": "windows_specific_changed",
    }
    reasons.update(labels[scope] for scope in scopes)


def _explicit_desktop_groups(path: str, config: Mapping[str, Any]) -> set[str]:
    """Return only reviewed path-pattern mappings, without keyword inference."""

    return {
        str(group)
        for group, raw_group in config["desktop_groups"].items()
        if any(fnmatch.fnmatchcase(path, pattern) for pattern in raw_group["path_patterns"])
    }


def _desktop_groups(path: str, config: Mapping[str, Any]) -> set[str]:
    explicit = _explicit_desktop_groups(path, config)
    if explicit:
        return explicit
    lowered = path.casefold()
    groups: set[str] = set()
    for group, raw_group in config["desktop_groups"].items():
        if any(keyword.casefold() in lowered for keyword in raw_group["keywords"]):
            groups.add(str(group))
    return groups


def _desktop_cells(
    *, groups: set[str], os_scope: set[str], config: Mapping[str, Any]
) -> set[tuple[str, str]]:
    if not groups:
        return {
            (str(cell["os"]), str(cell["shard"]))
            for cell in config["full_desktop_matrix"]
            if not os_scope or str(cell["os"]) in os_scope
        }
    selected_groups = groups or {"profiles", "ownership", "workbench"}
    platforms = os_scope or {"ubuntu-latest", "macos-latest", "windows-latest"}
    cells: set[tuple[str, str]] = set()
    if "ubuntu-latest" in platforms:
        cells.update(("ubuntu-latest", group) for group in selected_groups)
    if "macos-latest" in platforms:
        cells.update(("macos-latest", group) for group in selected_groups)
    if "windows-latest" in platforms:
        cells.update(("windows-latest", group) for group in selected_groups)
    return cells


def _path_exists(repo: Path, path: str, *, ref: str | None, directory: bool) -> bool:
    """Return whether *path* is present in the selected worktree or Git tree."""

    if ref is None:
        candidate = repo / path
        return candidate.is_dir() if directory else candidate.is_file()
    completed = subprocess.run(
        ["git", "cat-file", "-t", f"{ref}:{path}"],
        cwd=repo,
        check=False,
        capture_output=True,
        text=True,
    )
    expected_type = "tree" if directory else "blob"
    return completed.returncode == 0 and completed.stdout.strip() == expected_type


def _safe_test_execution_target(
    path: str, *, repo: Path, ref: str | None
) -> str | None:
    """Use an exact test when present, otherwise its nearest existing test directory."""

    if _path_exists(repo, path, ref=ref, directory=False):
        return path
    candidate = PurePosixPath(path).parent
    while candidate.as_posix() == "tests" or candidate.as_posix().startswith("tests/"):
        relative = candidate.as_posix()
        if _path_exists(repo, relative, ref=ref, directory=True):
            return relative
        if relative == "tests":
            break
        candidate = candidate.parent
    return None


def _windows_test_assignments(config: Mapping[str, Any]) -> Mapping[str, str]:
    """Return the effective governed assignment map, loading it once per plan."""

    raw_assignments = config.get(_LOADED_WINDOWS_ASSIGNMENTS_KEY)
    if isinstance(raw_assignments, Mapping):
        return raw_assignments
    assignments_path = config.get(_WINDOWS_ASSIGNMENTS_PATH_KEY)
    if not isinstance(assignments_path, Path):
        raise PlanError("Windows test assignment path was not loaded with the contract")
    assignments = _load_windows_test_assignments(
        assignments_path,
        allowed_shards=set(config["python_shard_families"]),
    )
    partitions_path = config.get(_WINDOWS_PARTITIONS_PATH_KEY)
    if not isinstance(partitions_path, Path):
        raise PlanError("Windows test partition path was not loaded with the contract")
    assignments = _load_windows_test_partitions(
        partitions_path,
        assignments=assignments,
        allowed_shards=set(config["full_python_matrix"]["windows"]),
    )
    if isinstance(config, dict):
        config[_LOADED_WINDOWS_ASSIGNMENTS_KEY] = assignments
    return assignments


def _is_test_module_path(path: str) -> bool:
    candidate = PurePosixPath(path)
    return (
        path.startswith("tests/")
        and candidate.name.startswith("test_")
        and candidate.suffix == ".py"
    )


def _test_module_name(path: str) -> str:
    candidate = PurePosixPath(path)
    if not _is_test_module_path(path):
        raise PlanError(f"cannot derive test module name from {path!r}")
    return ".".join((*candidate.parts[:-1], candidate.stem))


def _test_module_sources(
    repo: Path, *, ref: str | None
) -> dict[str, str]:
    """Read every current test module without executing repository code."""

    sources: dict[str, str] = {}
    if ref is None:
        for path in _repository_files_for_validation(repo):
            if not _is_test_module_path(path):
                continue
            candidate = repo / path
            if candidate.is_symlink():
                raise PlanError(f"test dependency analysis rejects symlink: {path}")
            try:
                sources[path] = candidate.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as exc:
                raise PlanError(f"cannot read test module {path}: {exc}") from exc
        return sources

    try:
        completed = subprocess.run(
            ["git", "archive", "--format=tar", ref, "--", "tests"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
        with tarfile.open(fileobj=io.BytesIO(completed.stdout), mode="r:") as archive:
            for member in archive.getmembers():
                path = PurePosixPath(member.name).as_posix()
                if not _is_test_module_path(path):
                    continue
                if not member.isfile():
                    raise PlanError(
                        f"test dependency analysis rejects non-file at {ref}: {path}"
                    )
                extracted = archive.extractfile(member)
                if extracted is None:
                    raise PlanError(f"cannot read test module at {ref}: {path}")
                sources[path] = extracted.read().decode("utf-8-sig", errors="strict")
    except (OSError, subprocess.CalledProcessError, tarfile.TarError, UnicodeError) as exc:
        raise PlanError(f"cannot inspect test modules at ref {ref!r}: {exc}") from exc
    return sources


def _relative_import_name(
    importer_module: str, *, level: int, module: str | None
) -> str:
    package = importer_module.split(".")[:-1]
    keep = len(package) - (level - 1)
    if level <= 0 or keep <= 0:
        raise PlanError(f"invalid relative import in test module {importer_module}")
    parts = package[:keep]
    if module:
        parts.extend(module.split("."))
    return ".".join(parts)


def _static_string_values(value: ast.expr) -> tuple[str, ...] | None:
    """Return a static string or string sequence without evaluating code."""

    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return (value.value,)
    if isinstance(value, (ast.List, ast.Tuple)):
        values: list[str] = []
        for item in value.elts:
            if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
                return None
            values.append(item.value)
        return tuple(values)
    return None


def _expression_mentions_test_module(value: ast.expr) -> bool:
    """Return whether a dynamic expression visibly names the test module tree."""

    for node in ast.walk(value):
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        literal = node.value
        if literal.startswith(("tests.", "test_")) or ".test_" in literal:
            return True
    return False


def _build_test_reverse_dependencies(
    *,
    repo: Path,
    ref: str | None,
    governed_paths: Iterable[str],
) -> dict[str, frozenset[str]]:
    """Return test-module consumers keyed by the helper module they import.

    Governed paths are included in the module index even when a file was
    deleted in the selected tree. That lets a remaining consumer of a deleted
    helper participate in the safe execution closure.
    """

    sources = _test_module_sources(repo, ref=ref)
    known_paths = set(sources)
    known_paths.update(governed_paths)
    module_to_path: dict[str, str] = {}
    suffix_to_paths: dict[str, set[str]] = {}
    for path in sorted(known_paths):
        module_name = _test_module_name(path)
        previous = module_to_path.setdefault(module_name, path)
        if previous != path:
            raise PlanError(f"duplicate test module identity: {module_name}")
        parts = module_name.split(".")
        for offset in range(len(parts)):
            suffix_to_paths.setdefault(".".join(parts[offset:]), set()).add(path)

    def resolve(module_name: str) -> str | None:
        exact = module_to_path.get(module_name)
        if exact is not None:
            return exact
        matches = suffix_to_paths.get(module_name, set())
        if len(matches) == 1:
            return next(iter(matches))
        looks_like_test = module_name.rsplit(".", 1)[-1].startswith("test_")
        if len(matches) > 1 and looks_like_test:
            raise PlanError(f"ambiguous imported test module: {module_name}")
        if not matches and looks_like_test and (
            module_name.startswith("tests.") or ".test_" in module_name
        ):
            raise PlanError(f"unresolved imported test module: {module_name}")
        return None

    reverse: dict[str, set[str]] = {}
    for consumer_path, source in sorted(sources.items()):
        importer_module = _test_module_name(consumer_path)
        try:
            tree = ast.parse(source, filename=consumer_path)
        except (SyntaxError, ValueError) as exc:
            raise PlanError(f"cannot parse test module {consumer_path}: {exc}") from exc

        importlib_bindings: set[str] = set()
        import_module_bindings: set[str] = set()
        builtins_bindings: set[str] = set()
        builtin_import_bindings: set[str] = {"__import__"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "importlib":
                        importlib_bindings.add(alias.asname or "importlib")
                    elif alias.name == "builtins":
                        builtins_bindings.add(alias.asname or "builtins")
            elif isinstance(node, ast.ImportFrom) and node.module == "importlib":
                import_module_bindings.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name == "import_module"
                )
            elif isinstance(node, ast.ImportFrom) and node.module == "builtins":
                builtin_import_bindings.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name == "__import__"
                )

        pytest_plugin_modules: list[str] = []
        for statement in tree.body:
            value: ast.expr | None = None
            owns_pytest_plugins = False
            if isinstance(statement, ast.Assign):
                owns_pytest_plugins = any(
                    isinstance(target, ast.Name) and target.id == "pytest_plugins"
                    for target in statement.targets
                )
                value = statement.value
            elif isinstance(statement, ast.AnnAssign):
                owns_pytest_plugins = (
                    isinstance(statement.target, ast.Name)
                    and statement.target.id == "pytest_plugins"
                )
                value = statement.value
            elif isinstance(statement, ast.AugAssign):
                owns_pytest_plugins = (
                    isinstance(statement.target, ast.Name)
                    and statement.target.id == "pytest_plugins"
                )
            if not owns_pytest_plugins:
                continue
            if value is None:
                raise PlanError(
                    f"cannot resolve pytest_plugins declaration in {consumer_path}"
                )
            static_plugins = _static_string_values(value)
            if static_plugins is None:
                raise PlanError(
                    f"cannot resolve pytest_plugins declaration in {consumer_path}"
                )
            pytest_plugin_modules.extend(static_plugins)

        imported_paths: set[str] = set()
        for module_name in pytest_plugin_modules:
            imported = resolve(module_name)
            if imported is not None and imported != consumer_path:
                imported_paths.add(imported)
        for node in ast.walk(tree):
            module_names: list[str] = []
            if isinstance(node, ast.Import):
                module_names.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    base = _relative_import_name(
                        importer_module,
                        level=node.level,
                        module=node.module,
                    )
                else:
                    base = node.module or ""
                if base:
                    module_names.append(base)
                    if resolve(base) is None:
                        for alias in node.names:
                            if alias.name != "*":
                                module_names.append(f"{base}.{alias.name}")
            elif isinstance(node, ast.Call) and node.args:
                dynamic_import = False
                if isinstance(node.func, ast.Name):
                    dynamic_import = node.func.id in (
                        import_module_bindings | builtin_import_bindings
                    )
                elif isinstance(node.func, ast.Attribute) and isinstance(
                    node.func.value, ast.Name
                ):
                    dynamic_import = (
                        node.func.attr == "import_module"
                        and node.func.value.id in importlib_bindings
                    ) or (
                        node.func.attr == "__import__"
                        and node.func.value.id in builtins_bindings
                    )
                if dynamic_import:
                    static_modules = _static_string_values(node.args[0])
                    if static_modules is not None and len(static_modules) == 1:
                        module_names.extend(static_modules)
                    elif _expression_mentions_test_module(node.args[0]):
                        raise PlanError(
                            f"cannot resolve dynamic test module import in {consumer_path}"
                        )

            for module_name in module_names:
                imported = resolve(module_name)
                if imported is not None and imported != consumer_path:
                    imported_paths.add(imported)

        for imported in imported_paths:
            reverse.setdefault(imported, set()).add(consumer_path)
    return {path: frozenset(consumers) for path, consumers in reverse.items()}


def _test_dependency_closure(
    path: str, reverse_dependencies: Mapping[str, frozenset[str]]
) -> set[str]:
    selected = {path}
    pending = [path]
    while pending:
        imported = pending.pop()
        for consumer in sorted(reverse_dependencies.get(imported, ())):
            if consumer in selected:
                continue
            selected.add(consumer)
            pending.append(consumer)
    return selected


def _is_macos_recovery_test(path: str, config: Mapping[str, Any]) -> bool:
    return any(
        _matches_input(path, pattern)
        for pattern in config[_MACOS_RECOVERY_TEST_INPUTS_KEY]
    )


def _add_python_target(
    path: str, targets: set[str], suites: set[str], reasons: set[str]
) -> str | None:
    shared_prefixes = (
        "src/opensquilla/agent/",
        "src/opensquilla/agents/",
        "src/opensquilla/application/",
        "src/opensquilla/engine/",
        "src/opensquilla/safety/",
    )
    if path.startswith(shared_prefixes):
        suites.discard("python-targeted")
        suites.add("python-full")
        targets.clear()
        targets.add("tests")
        reasons.add("python_shared_core")
        return "shared"

    for prefixes, rule_targets in _PYTHON_TARGET_RULES:
        if any(path == prefix or path.startswith(prefix) for prefix in prefixes):
            if "python-full" not in suites:
                suites.add("python-targeted")
                targets.update(rule_targets)
            reasons.add("python_targeted")
            return "targeted"

    platform_prefixes = (
        "src/opensquilla/artifact_session/",
        "src/opensquilla/migration/",
        "src/opensquilla/persistence/",
        "src/opensquilla/recovery/",
        "src/opensquilla/sandbox/",
        "src/opensquilla/session/",
        "src/opensquilla/tools/",
        "src/opensquilla/uninstall/",
    )
    platform_exact_prefixes = (
        "src/opensquilla/artifact",
        "src/opensquilla/gateway_lifecycle",
        "src/opensquilla/process_ownership",
        "src/opensquilla/process_tree",
        "src/opensquilla/profile",
        "src/opensquilla/prompt_annotations",
        "src/opensquilla/shell",
        "src/opensquilla/tool_boundary",
    )
    if path.startswith(platform_prefixes) or path.startswith(platform_exact_prefixes):
        if "python-full" not in suites:
            suites.add("python-targeted")
            targets.update(
                {
                    "tests/test_desktop",
                    "tests/test_migration",
                    "tests/test_migrations",
                    "tests/test_persistence",
                    "tests/test_recovery",
                    "tests/test_sandbox",
                    "tests/test_session",
                    "tests/test_tools",
                }
            )
        reasons.add("python_platform_sensitive")
        return "platform"
    return None


def _add_test_target(
    path: str,
    targets: set[str],
    suites: set[str],
    reasons: set[str],
    windows_shards: set[str],
    assignments: Mapping[str, str],
    reverse_dependencies: Mapping[str, frozenset[str]],
    repo: Path,
    ref: str | None,
) -> set[str] | None:
    """Select one governed test plus every recursive test-module consumer."""

    if not isinstance(assignments.get(path), str):
        return None
    execution_target = _safe_test_execution_target(path, repo=repo, ref=ref)
    if execution_target is None:
        reasons.add("deleted_test_without_safe_target")
        return None

    selected_paths = _test_dependency_closure(path, reverse_dependencies)
    selected_targets = {path: execution_target}
    for selected_path in sorted(selected_paths - {path}):
        shard = assignments.get(selected_path)
        if not isinstance(shard, str):
            reasons.add("test_dependency_ungoverned")
            return None
        if not _path_exists(repo, selected_path, ref=ref, directory=False):
            reasons.add("test_dependency_missing")
            return None
        selected_targets[selected_path] = selected_path

    if "python-full" not in suites:
        suites.add("python-targeted")
        targets.update(selected_targets.values())
    suites.add("windows-high-risk")
    windows_shards.update(str(assignments[selected_path]) for selected_path in selected_paths)
    reasons.add("test_only_targeted")
    if execution_target != path:
        reasons.add("deleted_test_targeted")
    if len(selected_paths) > 1:
        reasons.add("test_dependency_closure")
    return selected_paths


def _tracked_blob_ids(repo: Path, ref: str) -> dict[str, tuple[str, str]]:
    completed = subprocess.run(
        ["git", "ls-tree", "-r", "-z", ref],
        cwd=repo,
        check=True,
        capture_output=True,
    )
    result: dict[str, tuple[str, str]] = {}
    for raw_entry in completed.stdout.split(b"\0"):
        if not raw_entry:
            continue
        metadata, raw_path = raw_entry.split(b"\t", 1)
        mode, object_type, object_id = metadata.decode("ascii").split()
        if object_type != "blob":
            continue
        result[raw_path.decode("utf-8", errors="strict")] = (mode, object_id)
    return result


def _tracked_files(repo: Path) -> list[str]:
    try:
        completed = subprocess.run(
            ["git", "ls-files", "-z"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return sorted(
            path.relative_to(repo).as_posix()
            for path in repo.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(repo).parts
        )
    return sorted(
        item.decode("utf-8", errors="strict")
        for item in completed.stdout.split(b"\0")
        if item
    )


def _matches_input(path: str, pattern: str) -> bool:
    if pattern.endswith("/**"):
        return fnmatch.fnmatchcase(path, f"{pattern[:-3]}/*")
    return fnmatch.fnmatchcase(path, pattern)


def _repository_files_for_validation(repo: Path) -> list[str]:
    """Return tracked and non-ignored pending files for config validation."""

    try:
        completed = subprocess.run(
            ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
            cwd=repo,
            check=True,
            capture_output=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return sorted(
            path.relative_to(repo).as_posix()
            for path in repo.rglob("*")
            if (path.is_file() or path.is_symlink())
            and ".git" not in path.relative_to(repo).parts
        )
    paths = [
        item.decode("utf-8", errors="strict")
        for item in completed.stdout.split(b"\0")
        if item
    ]
    # ``git ls-files --cached`` retains paths deleted in an uncommitted
    # worktree. They are useful to change classification but cannot be parsed
    # as current test-module sources, so exclude only physically absent paths
    # from repository-content validation.
    return sorted(path for path in paths if (repo / path).exists())


def _validate_execution_input_patterns(
    config: Mapping[str, Any], repo: Path
) -> None:
    """Reject suite input patterns that cannot contribute to a repository digest."""

    files = _repository_files_for_validation(repo)
    if not files:
        raise PlanError(f"cannot validate suite execution_inputs in empty repository {repo}")

    file_set = set(files)
    # Literal inputs are membership checks, not full repository glob scans.
    # Share wildcard answers across suites within this validation only; later
    # calls must observe newly added/deleted files and changed configuration.
    matches: dict[str, bool] = {}
    unmatched: list[tuple[str, str]] = []
    for suite_id, raw_suite in sorted(config["suites"].items()):
        for pattern in raw_suite["execution_inputs"]:
            if pattern not in matches:
                matches[pattern] = (
                    any(_matches_input(path, pattern) for path in files)
                    if any(character in pattern for character in "*?[")
                    else pattern in file_set
                )
            if not matches[pattern]:
                unmatched.append((suite_id, pattern))
    if unmatched:
        details = ", ".join(
            f"{suite_id}:{pattern}" for suite_id, pattern in unmatched
        )
        raise PlanError(
            "suite execution_inputs match no repository files: " + details
        )


def _blob_digest(path: Path) -> str:
    digest = hashlib.sha256()
    if path.is_symlink():
        digest.update(b"symlink\0")
        digest.update(os.readlink(path).encode("utf-8"))
    else:
        digest.update(b"file\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def suite_execution_digests(
    suite_ids: Iterable[str],
    *,
    repo: Path,
    config: Mapping[str, Any],
    ref: str | None = None,
) -> dict[str, str]:
    """Hash each required suite's contract and matching repository inputs."""

    tracked_blobs: dict[str, tuple[str, str]] | None
    try:
        tracked_blobs = _tracked_blob_ids(repo, ref or "HEAD")
    except (OSError, subprocess.CalledProcessError, ValueError):
        if ref is not None:
            raise PlanError(f"cannot resolve suite execution digest ref {ref!r}")
        tracked_blobs = None
    files = sorted(tracked_blobs) if tracked_blobs is not None else _tracked_files(repo)
    blob_cache: dict[str, str] = {}
    result: dict[str, str] = {}
    raw_suites = config["suites"]
    for suite_id in sorted(set(suite_ids)):
        raw_suite = raw_suites[suite_id]
        patterns = raw_suite["execution_inputs"]
        matched = sorted(
            path for path in files if any(_matches_input(path, pattern) for pattern in patterns)
        )
        digest = hashlib.sha256()
        digest.update(_canonical_bytes({"schema_version": SCHEMA_VERSION, **raw_suite}))
        for relative in matched:
            encoded = relative.encode("utf-8")
            digest.update(len(encoded).to_bytes(4, "big"))
            digest.update(encoded)
            if tracked_blobs is not None:
                mode, object_id = tracked_blobs[relative]
                digest.update(mode.encode("ascii"))
                digest.update(bytes.fromhex(object_id))
            else:
                if relative not in blob_cache:
                    blob_cache[relative] = _blob_digest(repo / relative)
                digest.update(bytes.fromhex(blob_cache[relative]))
        result[suite_id] = digest.hexdigest()
    return result


def windows_nsis_upgrade_cells(profile: str) -> list[dict[str, str]]:
    """Return the installed-package cases for a validated acceptance profile."""
    if profile not in {"smoke", "full"}:
        raise ValueError(f"unknown Windows NSIS acceptance profile: {profile}")
    baselines = ("0.5.3", "0.5.4") if profile == "full" else ("0.5.4",)
    scenarios = ("baseline", "readlock", "longpath") if profile == "full" else ("baseline",)
    return [
        {"baseline": baseline, "install-path": path, "scenario": scenario}
        for baseline in baselines
        for path in ("default", "custom")
        for scenario in scenarios
    ] + [
        {"baseline": baseline, "install-path": path, "scenario": scenario}
        for baseline, scenario in (("0.5.8", "baseline"), ("fresh", "fresh"))
        for path in ("default", "custom")
    ]


def _execution_matrices(
    required_suites: Sequence[str],
    desktop_cells: set[tuple[str, str]],
    targeted_windows_shards: set[str],
    windows_full_matrix: bool,
    config: Mapping[str, Any],
    windows_nsis_profile: str = "full",
) -> tuple[dict[str, list[str]], list[dict[str, str]]]:
    """Return canonical Python and all-platform execution matrices."""

    suites = set(required_suites)
    physical_windows_shards: set[str] = set()
    for shard in targeted_windows_shards:
        if shard in config["full_python_matrix"]["windows"]:
            physical_windows_shards.add(shard)
        elif shard in config["python_shard_families"]:
            physical_windows_shards.update(
                physical for physical in config["full_python_matrix"]["windows"]
                if physical.rsplit("-", 1)[0] == shard
            )
        else:
            raise PlanError(f"unknown Windows execution shard: {shard}")
    python_matrix = {
        "ubuntu": (
            list(config["full_python_matrix"]["ubuntu"])
            if "python-full" in suites
            else []
        ),
        "windows": (
            (
                list(config["full_python_matrix"]["windows"])
                if windows_full_matrix
                else sorted(physical_windows_shards)
            )
            if "windows-high-risk" in suites
            else []
        ),
    }
    cells: set[tuple[str, str, str]] = set()
    for suite_id in suites:
        for os_name, shard in _FIXED_PLATFORM_MATRIX.get(suite_id, ()):
            cells.add((suite_id, os_name, shard))
    if "windows-nsis-regression" in suites:
        cells.update(
            ("windows-nsis-regression", "windows-2022",
             f"{cell['baseline']}-{cell['install-path']}-{cell['scenario']}")
            for cell in windows_nsis_upgrade_cells(windows_nsis_profile)
        )
    if "desktop-recovery-e2e" in suites:
        cells.update(
            ("desktop-recovery-e2e", os_name, shard)
            for os_name, shard in desktop_cells
        )
    if "python-full" in suites:
        cells.update(
            ("python-full", "ubuntu-latest", shard)
            for shard in python_matrix["ubuntu"]
        )
    if "windows-high-risk" in suites:
        cells.update(
            ("windows-high-risk", "windows-latest", shard)
            for shard in python_matrix["windows"]
        )
        if "desktop-installer-contracts-1" in python_matrix["windows"]:
            cells.update(
                ("windows-high-risk", "windows-latest", f"bundle-{partition}")
                for partition in range(1, 5)
            )
    missing = sorted(
        suites
        - set(_FIXED_PLATFORM_MATRIX)
        - {"desktop-recovery-e2e", "python-full", "windows-high-risk"}
    )
    if missing:
        raise PlanError("suite platform matrix is missing: " + ", ".join(missing))
    platform_matrix = [
        {"suite": suite_id, "os": os_name, "shard": shard}
        for suite_id, os_name, shard in sorted(cells)
    ]
    return python_matrix, platform_matrix


def _full_desktop_cells(config: Mapping[str, Any]) -> set[tuple[str, str]]:
    return {
        (str(cell["os"]), str(cell["shard"]))
        for cell in config["full_desktop_matrix"]
    }


def _add_noncritical_ci_path(
    path: str,
    *,
    suites: set[str],
    targets: set[str],
    reasons: set[str],
) -> bool:
    """Route a registered non-merge-critical GitHub control-plane path."""

    if path.startswith(".github/workflows/"):
        suites.add("python-targeted")
        targets.add("tests/test_ci/test_workflows.py")
        if path == ".github/workflows/wheelhouse-release.yml":
            targets.add("tests/test_ci/test_upgrade_baselines.py")
            targets.add("tests/test_ci/test_release_signing_preflight.py")
        reasons.add("workflow_contract_changed")
        return True
    script_targets = _NONCRITICAL_CI_SCRIPT_TARGETS.get(path)
    if script_targets is None:
        return False
    suites.add("python-targeted")
    targets.update(script_targets)
    reasons.add("github_script_contract_changed")
    if path.startswith(
        (
            ".github/scripts/prestage-release-to-oss",
            ".github/scripts/release_signing_preflight",
            ".github/scripts/release_protocol_preflight",
            ".github/scripts/verify-release-",
            ".github/scripts/verify-windows-signatures",
            ".github/scripts/verify_desktop_slim_size",
        )
    ):
        suites.add("release-packaging")
        reasons.add("packaging_changed")
    return True


def plan_changes(
    changed_paths: Iterable[str],
    *,
    repo: Path,
    config: Mapping[str, Any],
    ref: str | None = None,
) -> dict[str, object]:
    """Return a canonicalizable suite plan for *changed_paths*."""

    paths, invalid_paths = _normalize_changed_paths(changed_paths)
    suites = set(config["baseline_suites"])
    reasons: set[str] = set()
    targets: set[str] = set()
    targeted_windows_shards: set[str] = set()
    windows_full_matrix = False
    desktop_cells: set[tuple[str, str]] = set()
    test_reverse_dependencies: dict[str, frozenset[str]] | None = None
    test_dependency_analysis_failed = False
    full_fallback = False
    windows_nsis_full = any(
        fnmatch.fnmatchcase(path, pattern)
        for path in paths for pattern in _WINDOWS_NSIS_FULL_INPUTS
    )
    if windows_nsis_full:
        suites.add("windows-nsis-regression")
    all_docs = bool(paths) and not invalid_paths
    merge_critical_inputs = config.get(_MERGE_CRITICAL_INPUTS_KEY)
    if not isinstance(merge_critical_inputs, frozenset):
        raise PlanError("merge-critical inputs were not loaded with the suite contract")

    if invalid_paths:
        full_fallback = True
        reasons.add("invalid_changed_path")
        all_docs = False
    if not paths:
        full_fallback = True
        reasons.add("empty_change_set")
        all_docs = False

    for path in paths:
        # Dependency metadata must fail closed even when it is added beneath a
        # documentation directory; docs-only routing is not a trust boundary.
        if _is_docs(path) and not _is_dependency(path):
            if path == "README.md" or (
                "/" not in path
                and path.startswith("README.")
                and path.endswith(".md")
            ):
                suites.add("release-packaging")
                reasons.add("packaging_changed")
            continue
        all_docs = False

        if path == ".ci/run-all":
            full_fallback = True
            reasons.add("explicit_full")
            continue

        if path in merge_critical_inputs:
            full_fallback = True
            reasons.add("ci_policy_changed")
            continue

        dependency_domain = _dependency_domain(path)
        if dependency_domain in {"python", "webui", "electron"} or any(
            fnmatch.fnmatchcase(path, pattern) for pattern in _WINDOWS_NSIS_INPUTS
        ):
            suites.add("windows-nsis-regression")
        if dependency_domain == "python":
            suites.update(
                {
                    "desktop-recovery-e2e",
                    "frontend-artifact",
                    "frontend-validation",
                    "macos-recovery",
                    "managed-toolchain",
                    "python-full",
                    "release-packaging",
                    "skill-hub",
                    "webui-chat-recovery",
                    "wheel-webui-roundtrip",
                    "windows-high-risk",
                }
            )
            desktop_cells.update(_full_desktop_cells(config))
            targets.clear()
            targets.add("tests")
            windows_full_matrix = True
            reasons.add("python_dependency_changed")
            continue
        if dependency_domain == "webui":
            suites.update(
                {
                    "frontend-artifact",
                    "frontend-validation",
                    "webui-chat-recovery",
                    "wheel-webui-roundtrip",
                }
            )
            reasons.add("webui_dependency_changed")
            continue
        if dependency_domain == "electron":
            suites.update(
                {
                    "desktop-recovery-e2e",
                    "desktop-static",
                    "frontend-artifact",
                    "release-packaging",
                }
            )
            desktop_cells.update(_full_desktop_cells(config))
            reasons.add("electron_dependency_changed")
            continue
        if dependency_domain == "tui":
            suites.update({"python-targeted", "tui"})
            targets.add(_TUI_HOST_COMPANION_TEST)
            reasons.add("tui_dependency_changed")
            continue
        if _is_dependency(path):
            full_fallback = True
            reasons.add("unknown_dependency_manifest")
            continue

        if path.startswith(("src/opensquilla/mcp/", "src/opensquilla/mcp_server/",
                            "tests/test_mcp/", "tests/test_mcp_server/")):
            suites.update({"desktop-recovery-e2e", "frontend-artifact"})
            desktop_cells.update(_desktop_cells(
                groups={"ownership"}, os_scope=set(), config=config,
            ))
            reasons.add("mcp_native_transport_changed")

        if _is_webui_boundary_input(path):
            suites.add("python-targeted")
            targets.update(_WEBUI_ARCHITECTURE_TEST_TARGETS)

        if _is_gateway_contract_input(path):
            suites.update({"frontend-artifact", "frontend-validation"})
            reasons.add("gateway_contract_changed")
            continue

        if path == ".github/scripts/windows_test_durations.json":
            suites.add("python-targeted")
            targets.add("tests/test_ci/test_windows_test_shards.py")
            reasons.add("scheduling_metadata_changed")
            continue
        if path == ".github/scripts/windows_test_assignments.json":
            suites.update({"python-targeted", "windows-high-risk"})
            targets.add("tests/test_ci/test_windows_test_shards.py")
            windows_full_matrix = True
            reasons.add("windows_shard_layout_changed")
            continue

        if path in _WINDOWS_NATIVE_WRITE_VIEW_INPUTS:
            # These contracts exercise only newly allocated temporary roots.
            # Run their portable checks on Linux and native path semantics in
            # the existing Windows ownership cell; never invoke a real profile.
            suites.update({"frontend-artifact", "desktop-recovery-e2e", "release-packaging"})
            desktop_cells.add(("windows-latest", "ownership"))
            reasons.add("windows_native_write_view_contract_changed")

        if path.startswith("tests/test_ci/"):
            execution_target = _safe_test_execution_target(
                path, repo=repo, ref=ref
            )
            if execution_target is None:
                full_fallback = True
                reasons.add("ci_contract_test_unsafe")
            else:
                suites.add("python-targeted")
                targets.add(execution_target)
                reasons.add("ci_contract_test_changed")
            continue
        if _add_noncritical_ci_path(
            path, suites=suites, targets=targets, reasons=reasons
        ):
            continue
        if path.startswith((".github/scripts/", ".github/ci/")):
            full_fallback = True
            reasons.add("unregistered_ci_control_path")
            continue

        if path.startswith("tests/"):
            assignments = _windows_test_assignments(config)
            if not isinstance(assignments.get(path), str):
                full_fallback = True
                reasons.add("unknown_path")
                continue
            if test_dependency_analysis_failed:
                full_fallback = True
                reasons.add("test_dependency_analysis_uncertain")
                continue
            if test_reverse_dependencies is None:
                try:
                    test_reverse_dependencies = _build_test_reverse_dependencies(
                        repo=repo,
                        ref=ref,
                        governed_paths=assignments,
                    )
                except PlanError:
                    test_dependency_analysis_failed = True
                    full_fallback = True
                    reasons.add("test_dependency_analysis_uncertain")
                    continue

            selected_test_paths = _add_test_target(
                path,
                targets,
                suites,
                reasons,
                targeted_windows_shards,
                assignments,
                test_reverse_dependencies,
                repo,
                ref,
            )
            if selected_test_paths is None:
                full_fallback = True
                reasons.add("test_dependency_unsafe")
                continue

            for selected_test_path in sorted(selected_test_paths):
                if selected_test_path.startswith("tests/test_packaging/") or (
                    selected_test_path == "tests/test_release_consistency.py"
                ):
                    suites.add("release-packaging")
                    reasons.add("packaging_changed")
                if _managed_toolchain_targets(selected_test_path) is not None:
                    suites.add("managed-toolchain")
                    reasons.add("toolchain_changed")
                if _is_skill_hub_input(selected_test_path):
                    suites.add("skill-hub")
                    reasons.add("skill_hub_changed")
                if _is_macos_recovery_test(selected_test_path, config):
                    suites.add("macos-recovery")
                    reasons.add("macos_recovery_test_changed")

                # Test filenames often contain product-domain words such as
                # ``workbench`` or ``recovery``. Those words do not change the
                # product and must not wake native E2E. A reviewed path_patterns
                # entry remains the explicit escape hatch for a test that really
                # owns a Desktop harness contract.
                groups = _explicit_desktop_groups(selected_test_path, config)
                if groups:
                    suites.add("desktop-recovery-e2e")
                    desktop_cells.update(
                        _desktop_cells(
                            groups=groups,
                            os_scope=_os_scope(selected_test_path),
                            config=config,
                        )
                    )
                    reasons.update(
                        f"desktop_{group}_test_changed" for group in groups
                    )
            continue

        if path.startswith("opensquilla-webui/") or path.startswith(
            "src/opensquilla/gateway/static/dist/"
        ):
            suites.update(
                {
                    "frontend-artifact",
                    "frontend-validation",
                    "webui-chat-recovery",
                }
            )
            reasons.add("webui_changed")
            os_scope = _os_scope(path)
            _add_os_reason_codes(os_scope, reasons)
            groups = _desktop_groups(path, config)
            if groups or "platform/desktop" in path.casefold():
                suites.update({"desktop-recovery-e2e", "desktop-static"})
                desktop_cells.update(
                    _desktop_cells(groups=groups, os_scope=os_scope, config=config)
                )
                reasons.update(f"desktop_{group}_changed" for group in groups)
            continue

        if path.startswith("desktop/"):
            if (
                _is_windows_retained_interaction_input(path)
                or _is_windows_cached_handoff_input(path)
            ):
                suites.update({"python-targeted", "release-packaging"})
                targets.add("tests/test_ci/test_windows_signed_update_audit.py")
                reasons.add(
                    "windows_cached_handoff_contract_changed"
                    if _is_windows_cached_handoff_input(path)
                    else "windows_retained_interaction_contract_changed"
                )
            os_scope = _os_scope(path)
            _add_os_reason_codes(os_scope, reasons)
            suites.update(
                {"desktop-recovery-e2e", "desktop-static", "frontend-artifact"}
            )
            if not os_scope or "macos-latest" in os_scope:
                suites.add("macos-recovery")
            if not os_scope or "windows-latest" in os_scope:
                suites.add("windows-high-risk")
                windows_full_matrix = True
            groups = _desktop_groups(path, config)
            if groups:
                reasons.update(f"desktop_{group}_changed" for group in groups)
            else:
                reasons.add("desktop_generic_changed")
            if not groups or "profiles" in groups:
                suites.add("webui-chat-recovery")
            desktop_cells.update(
                _desktop_cells(groups=groups, os_scope=os_scope, config=config)
            )
            continue

        if path in _PACKAGING_EXACT or path.startswith(
            ("src/opensquilla/uninstall/",)
        ):
            suites.update(
                {"release-packaging", "wheel-webui-roundtrip", "windows-high-risk"}
            )
            windows_full_matrix = True
            reasons.add("packaging_changed")
            continue

        managed_toolchain_targets = _managed_toolchain_targets(path)
        if managed_toolchain_targets is not None:
            suites.update({"managed-toolchain", "python-targeted", "windows-high-risk"})
            if _is_skill_hub_input(path):
                suites.add("skill-hub")
                reasons.add("skill_hub_changed")
            windows_full_matrix = True
            targets.update(managed_toolchain_targets)
            reasons.add("toolchain_changed")
            continue

        if path.startswith("src/opensquilla/cli/tui/opentui/package/") or path.startswith(
            "packages/opensquilla-tui-host/"
        ):
            suites.add("tui")
            reasons.add("tui_changed")
            continue

        os_scope = _os_scope(path)
        _add_os_reason_codes(os_scope, reasons)
        if path.startswith("src/opensquilla/"):
            if _is_skill_hub_input(path):
                suites.add("skill-hub")
                reasons.add("skill_hub_changed")
            python_kind = _add_python_target(path, targets, suites, reasons)
            if python_kind is not None:
                groups = _desktop_groups(path, config)
                if groups:
                    desktop_cells.update(
                        _desktop_cells(groups=groups, os_scope=os_scope, config=config)
                    )
                    suites.update({"desktop-recovery-e2e", "frontend-artifact"})
                    if "profiles" in groups:
                        suites.add("webui-chat-recovery")
                    if not os_scope or "macos-latest" in os_scope:
                        suites.add("macos-recovery")
                    if not os_scope or "windows-latest" in os_scope:
                        suites.add("windows-high-risk")
                        windows_full_matrix = True
                    reasons.update(f"desktop_{group}_changed" for group in groups)
                elif path.startswith("src/opensquilla/gateway/"):
                    suites.add("webui-chat-recovery")
                if python_kind == "platform":
                    if not os_scope or "macos-latest" in os_scope:
                        suites.add("macos-recovery")
                    if not os_scope or "windows-latest" in os_scope:
                        suites.add("windows-high-risk")
                        windows_full_matrix = True
                    if not groups:
                        desktop_cells.update(
                            _desktop_cells(groups=groups, os_scope=os_scope, config=config)
                        )
                    if desktop_cells:
                        suites.add("desktop-recovery-e2e")
                        if not groups or "profiles" in groups:
                            suites.add("webui-chat-recovery")
                elif os_scope:
                    if "windows-latest" in os_scope:
                        suites.add("windows-high-risk")
                        windows_full_matrix = True
                    if "macos-latest" in os_scope:
                        suites.add("macos-recovery")
                continue
            full_fallback = True
            reasons.add("unknown_path")
            continue

        if path.startswith("migrations/"):
            suites.update(
                {
                    "desktop-recovery-e2e",
                    "macos-recovery",
                    "python-targeted",
                    "webui-chat-recovery",
                    "windows-high-risk",
                }
            )
            windows_full_matrix = True
            targets.update({"tests/test_migration", "tests/test_migrations"})
            desktop_cells.update(
                _desktop_cells(groups={"profiles"}, os_scope=os_scope, config=config)
            )
            reasons.add("python_platform_sensitive")
            continue

        if path.startswith("service-units/"):
            suites.update({"python-targeted", "release-packaging"})
            targets.add("tests/test_packaging")
            reasons.update({"linux_specific_changed", "packaging_changed"})
            continue

        full_fallback = True
        reasons.add("unknown_path")

    if all_docs:
        reasons.add("docs_only")

    if full_fallback:
        suites = set(config["full_suites"])
        desktop_cells = {
            (str(cell["os"]), str(cell["shard"]))
            for cell in config["full_desktop_matrix"]
        }
        targets = {"tests"}
        windows_full_matrix = True
    elif "python-full" in suites:
        suites.discard("python-targeted")
        targets = {"tests"}

    # Keep capacity checks out of ordinary shards/preflights, but require them
    # for their runtime dependencies and every complete offline Python plan.
    # Unknown paths and CI-policy changes still select full_suites above.
    if "python-full" in suites or any(
        path.startswith((
            "src/opensquilla/gateway/", "src/opensquilla/session/",
            "src/opensquilla/persistence/", "src/opensquilla/recovery/",
            "src/opensquilla/safety/", "src/opensquilla/config/",
            "src/opensquilla/contracts/",
        )) or path in {
            "src/opensquilla/provider/types.py",
            "tests/test_gateway/test_task_runtime_terminal_cleanup.py",
        }
        for path in paths
    ):
        suites.add("python-stress")

    # These synthetic renderer workloads depend on the WebUI and its fixtures.
    # Backend/desktop-only recovery changes still run the ordinary browser
    # contracts, including the 1,000-row pagination case, without repeating the
    # 34,000-event flood and 3,000-row capacity case. Full/dependency plans stay
    # conservative. Both browser phases share one runner and verified artifact.
    if "webui-chat-recovery" in suites and (
        full_fallback or any(
            path.startswith("opensquilla-webui/")
            or _dependency_domain(path) == "python"
            for path in paths
        )
    ):
        suites.add("webui-capacity")

    # Browser, Electron, and wheel consumers use the verified WebUI artifact.
    # Keep this dependency closure in the planner so a selected consumer can
    # never be skipped merely because its producer was omitted.
    if suites.intersection(
        {
            "webui-chat-recovery",
            "desktop-recovery-e2e",
            "wheel-webui-roundtrip",
            "windows-nsis-regression",
        }
    ):
        suites.add("frontend-artifact")

    required_suites = sorted(suites)
    # Windows keeps the browser/router contracts in their original owner;
    # each audited Electron script gets its own hosted runner. Preserve every
    # internal launch/restart/recovery sequence inside the unchanged scripts.
    if ("windows-latest", "profiles") in desktop_cells:
        desktop_cells.update(("windows-latest", shard) for shard in WINDOWS_PROFILES_SHARDS)
    windows_nsis_profile = "full" if full_fallback or windows_nsis_full else "smoke"
    python_matrix, platform_matrix = _execution_matrices(
        required_suites,
        desktop_cells,
        targeted_windows_shards,
        windows_full_matrix,
        config,
        windows_nsis_profile,
    )
    digests = suite_execution_digests(
        required_suites, repo=repo, config=config, ref=ref
    )
    payload: dict[str, object] = {
        "required_suites": required_suites,
        "desktop_matrix": [
            {"os": os_name, "shard": shard}
            for os_name, shard in sorted(desktop_cells)
        ],
        "python_matrix": python_matrix,
        "platform_matrix": platform_matrix,
        "windows_nsis_profile": windows_nsis_profile,
        "python_targets": sorted(targets),
        "full_fallback": full_fallback,
        "reason_codes": sorted(reasons),
        "suite_execution_digests": digests,
    }
    payload["plan_digest"] = hashlib.sha256(_canonical_bytes(payload)).hexdigest()
    return payload


def _read_changed_file(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise PlanError(f"cannot read changed-files list {path}: {exc}") from exc


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("changed_files", type=Path)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--config", type=Path)
    parser.add_argument("--ref")
    parser.add_argument("--output", type=Path)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    repo = args.repo.resolve()
    config_path = (
        args.config.resolve() if args.config else (repo / DEFAULT_CONFIG).resolve()
    )
    try:
        plan = plan_changes(
            _read_changed_file(args.changed_files),
            repo=repo,
            config=load_config(config_path, repo=repo),
            ref=args.ref,
        )
    except PlanError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    rendered = canonical_json(plan)
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    sys.stdout.write(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
