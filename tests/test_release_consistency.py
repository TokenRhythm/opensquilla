from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import runpy
import sqlite3
import subprocess
import sys
import tomllib
from contextlib import closing
from pathlib import Path

import pytest
import yaml

CURRENT_VERSION = "0.5.9"
CURRENT_DESKTOP_VERSION = "0.5.9"
CURRENT_TAG = f"v{CURRENT_VERSION}"
HISTORICAL_PREVIEW_VERSION = "0.2.0rc1"
HISTORICAL_PREVIEW_TAG = f"v{HISTORICAL_PREVIEW_VERSION}"


def test_pyproject_version_matches_current_release() -> None:
    config = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    version = config["project"]["version"]
    assert version == CURRENT_VERSION, (
        f"pyproject.toml version must match the current release; got '{version}'"
    )


def test_lockfile_version_matches_current_release() -> None:
    lock = tomllib.loads(Path("uv.lock").read_text(encoding="utf-8"))
    package = next(item for item in lock["package"] if item["name"] == "opensquilla")

    assert package["version"] == CURRENT_VERSION


def test_desktop_electron_release_config_matches_current_release() -> None:
    package = json.loads(Path("desktop/electron/package.json").read_text(encoding="utf-8"))
    lock = json.loads(Path("desktop/electron/package-lock.json").read_text(encoding="utf-8"))
    build = package["build"]

    assert package["version"] == CURRENT_DESKTOP_VERSION
    assert lock["version"] == CURRENT_DESKTOP_VERSION
    assert lock["packages"][""]["version"] == CURRENT_DESKTOP_VERSION
    assert re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?", package["version"])
    assert not re.search(r"(?<=\d)(?:a|b|rc)\d+$", package["version"])
    assert package["repository"] == {
        "type": "git",
        "url": "https://github.com/TokenRhythm/opensquilla.git",
    }
    assert build["publish"] == [
        {"provider": "github", "owner": "TokenRhythm", "repo": "opensquilla"}
    ]
    assert build["appId"] == "ai.opensquilla.desktop"
    assert build["productName"] == "OpenSquilla"
    assert build["artifactName"] == "OpenSquilla-${version}-${os}-${arch}.${ext}"
    assert build["mac"]["target"] == ["dmg", "zip"]
    assert build["mac"].get("identity", "auto") is not None
    assert build["win"]["target"] == ["nsis"]
    assert build["nsis"]["oneClick"] is False
    assert build["nsis"]["allowToChangeInstallationDirectory"] is True
    assert build["nsis"]["deleteAppDataOnUninstall"] is False
    assert build["nsis"].get("guid") is None  # electron-builder derives it from the stable appId.
    assert build["nsis"]["include"] == "scripts/nsis/installer-progress.nsh"
    assert "script" not in build["nsis"]
    assert not Path("desktop/electron/build/installer.nsh").exists()
    package_verifier = Path("desktop/electron/scripts/verify-package.mjs").read_text(
        encoding="utf-8"
    )
    assert "deleteAppDataOnUninstall !== false" in package_verifier
    assert "verifyInstallerProgressPolicy" in package_verifier
    installer_policy = Path(
        "desktop/electron/scripts/installer-progress-policy.mjs"
    ).read_text(encoding="utf-8")
    assert "NSIS must not define a custom full installer script" in installer_policy
    assert "NSIS default build/installer.nsh override must not be present" in installer_policy


def test_release_workflow_builds_desktop_installers() -> None:
    workflow = Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")

    assert "name: Release Assets" in workflow
    assert "build-desktop-macos:" in workflow
    assert "build-desktop-windows:" in workflow
    assert "npx electron-builder --mac --publish never" in workflow
    assert "node scripts/build-signed-windows.cjs" in workflow
    assert "npm run fetch:runtimes" not in workflow
    assert workflow.count("verify-sandbox-package.mjs --source") == 2
    assert workflow.count("verify-sandbox-package.mjs --release-source") == 2
    assert "verify_desktop_slim_size.py" in workflow
    assert "--platform macos" in workflow
    assert "--platform windows" in workflow
    assert "desktop_asset_version" in workflow
    assert "OpenSquilla-{desktop_version}-mac-arm64.dmg" in workflow
    assert "OpenSquilla-{desktop_version}-win-x64.exe" in workflow
    assert "latest-mac.yml" in workflow
    assert "latest.yml" in workflow
    assert 'NOTES_FILE="docs/releases/${TAG#v}.md"' in workflow
    assert '--notes-file "${NOTES_FILE}"' in workflow
    assert 'gh release upload "${TAG}" dist/public/* --clobber' in workflow
    assert "& node scripts/test-packaged-first-send-renderer.mjs `" in workflow
    assert "--executable $candidate.Path `" in workflow
    assert "npm run test:packaged-first-send-renderer -- `" not in workflow

    first_send_gate = Path(
        "desktop/electron/scripts/test-packaged-first-send-renderer.mjs"
    ).read_text(encoding="utf-8")
    assert "const alreadyOnEmptyDraft" in first_send_gate
    assert "if (!alreadyOnEmptyDraft)" in first_send_gate
    assert "await header.waitFor({ state: 'attached'" in first_send_gate
    assert "establishStableHeaderIdentity(header, iteration)" in first_send_gate
    assert "HEADER_IDENTITY_SETTLE_MS" in first_send_gate
    assert "await header.getAttribute(HEADER_IDENTITY_ATTRIBUTE)" in first_send_gate
    assert "landingHeaderNode.evaluate" not in first_send_gate
    assert "await page.mouse.move(1, 1)" in first_send_gate
    first_send_evidence = Path(
        "desktop/electron/scripts/packaged-first-send-evidence.mjs"
    ).read_text(encoding="utf-8")
    assert "rendererErrors" in first_send_evidence
    assert "consoleErrorDetails" in first_send_gate
    assert "evaluateFirstSendEvidence" in first_send_gate
    assert "DESKTOP_GATEWAY_STARTUP_TIMEOUT_MS" in first_send_gate
    assert (
        "INITIAL_GATEWAY_CONNECTION_TIMEOUT_MS = "
        "DESKTOP_GATEWAY_STARTUP_TIMEOUT_MS + SEND_TIMEOUT_MS"
    ) in first_send_gate
    initial_connection = first_send_gate.index("reportPhase('gateway-readiness-start')")
    readiness_end = first_send_gate.index("reportPhase('gateway-ready')", initial_connection)
    readiness = first_send_gate[initial_connection:readiness_end]
    assert "await waitFor(" in readiness
    assert "desktop.getGatewayStatus()" in readiness
    assert "desktop.getGatewayConnection()" in readiness
    assert "gateway.owned === true" in readiness
    assert "gateway.status === 'ready'" in readiness
    assert "connection.status === 'ready'" in readiness
    assert "INITIAL_GATEWAY_CONNECTION_TIMEOUT_MS," in readiness
    assert "await page.locator('.chat-textarea').waitFor({ state: 'visible'" in readiness
    assert ".conn-pill.connected" not in first_send_gate
    probe_install = first_send_gate.index(
        "await page.addInitScript(installBrowserRpcProbe)", initial_connection
    )
    current_probe_install = first_send_gate.index(
        "await page.evaluate(installBrowserRpcProbe)", probe_install
    )
    assert initial_connection < probe_install < current_probe_install
    assert "await page.reload" not in first_send_gate
    assert "timeout: SEND_TIMEOUT_MS" in first_send_gate[current_probe_install:]
    assert "PLAYWRIGHT_ELECTRON_SANDBOX_ERRORS" in first_send_evidence
    assert "unexpectedRendererErrorCount" in first_send_evidence


@pytest.mark.parametrize(
    ("tag", "version", "desktop_version"),
    [
        ("v0.5.5", "0.5.5", "0.5.5"),
        ("v0.5.5rc1", "0.5.5rc1", "0.5.5-rc1"),
        ("", "0.5.5", "0.5.5"),
    ],
)
def test_release_artifact_staging_excludes_internal_files(
    tmp_path: Path, tag: str, version: str, desktop_version: str
) -> None:
    workflow = yaml.safe_load(
        Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")
    )
    steps = {step["name"]: step for step in workflow["jobs"]["publish-release"]["steps"]}
    verify = steps["Verify release asset set"]["run"]
    script = verify.split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    dist = tmp_path / "dist"
    dist.mkdir()
    names = [
        f"OpenSquilla-{desktop_version}-mac-arm64.dmg",
        f"OpenSquilla-{desktop_version}-mac-arm64.zip",
        f"OpenSquilla-{desktop_version}-mac-arm64.dmg.blockmap",
        f"OpenSquilla-{desktop_version}-mac-arm64.zip.blockmap",
        "latest-mac.yml",
        f"OpenSquilla-{desktop_version}-win-x64.exe",
        f"OpenSquilla-{desktop_version}-win-x64.exe.blockmap",
        "latest.yml",
        f"opensquilla-{version}-py3-none-any.whl",
    ]
    checksums = []
    for name in names:
        content = f"synthetic release asset: {name}\n".encode()
        (dist / name).write_bytes(content)
        checksums.append(f"{hashlib.sha256(content).hexdigest()}  {name}")
    (dist / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="utf-8")
    (dist / "audit-candidate.json").write_text('{"version": "synthetic"}', encoding="utf-8")
    (dist / "build.log").write_text("synthetic internal build log", encoding="utf-8")

    subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env={**os.environ, "RELEASE_TAG": tag},
        check=True,
        capture_output=True,
        text=True,
    )

    pattern = steps["Upload aggregate workflow artifact"]["with"]["path"]
    staged = {path.name: path for path in tmp_path.glob(pattern)}
    assert set(staged) == {*names, "SHA256SUMS"}
    for name, path in staged.items():
        assert path.read_bytes() == (dist / name).read_bytes()
    assert (dist / "audit-candidate.json").is_file()


def test_release_workflow_runs_v053_windows_upgrade_checks_on_server_2022() -> None:
    workflow = yaml.safe_load(
        Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")
    )

    assert workflow["jobs"]["build-desktop-windows"]["runs-on"] == "windows-2022"
    assert workflow["jobs"]["audit-downloaded-windows-release"]["runs-on"] == "windows-2022"


def test_tui_companion_remains_development_only() -> None:
    """A normal version tag must not publish the in-repo development host."""

    workflow_text = Path(".github/workflows/wheelhouse-release.yml").read_text(
        encoding="utf-8"
    )
    workflow = yaml.safe_load(workflow_text)
    jobs = workflow["jobs"]

    assert "build-tui-host-macos" not in jobs
    assert "build-tui-host-linux" not in jobs
    assert "opensquilla_tui_host-" not in workflow_text
    assert "write_tui_release_manifest.py" not in workflow_text
    assert "dist/install.sh" not in workflow_text

    installer = Path("install.sh").read_text(encoding="utf-8")
    assert "--tui-host-only" not in installer
    assert "opensquilla_tui_host-" not in installer


def _release_upload_script() -> str:
    workflow = yaml.safe_load(
        Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")
    )
    return next(
        step["run"]
        for step in workflow["jobs"]["publish-release"]["steps"]
        if step.get("name") == "Upload to GitHub Release"
    )


def _run_release_upload_with_fake_gh(
    tmp_path: Path,
    *,
    tag: str,
    draft: bool,
    prerelease: bool,
) -> tuple[subprocess.CompletedProcess[str], str]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True)
    call_log = tmp_path / "gh-calls.log"
    fake_gh = fake_bin / "gh"
    fake_gh.write_text(
        """#!/usr/bin/env bash
set -euo pipefail
printf '%s\\n' "$*" >> "$FAKE_GH_LOG"
if [[ "$*" == *"--json"* ]]; then
  printf '%s\\n' "$FAKE_RELEASE_STATE"
fi
""",
        encoding="utf-8",
    )
    fake_gh.chmod(0o755)
    env = os.environ.copy()
    env.update(
        {
            "FAKE_GH_LOG": str(call_log),
            "FAKE_RELEASE_STATE": json.dumps(
                {"assets": [], "isDraft": draft, "isPrerelease": prerelease}
            ),
            "GH_REPO": "TokenRhythm/opensquilla",
            "GH_TOKEN": "synthetic-test-token",
            "PATH": (
                f"{fake_bin}{os.pathsep}{Path(sys.executable).parent}{os.pathsep}{env['PATH']}"
            ),
            "TAG": tag,
        }
    )
    result = subprocess.run(
        ["bash", "-c", _release_upload_script()],
        cwd=Path.cwd(),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    calls = call_log.read_text(encoding="utf-8") if call_log.exists() else ""
    return result, calls


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="The release upload Bash step runs in the required Ubuntu packaging job.",
)
def test_release_upload_refuses_to_mutate_an_existing_public_release(tmp_path: Path) -> None:
    result, calls = _run_release_upload_with_fake_gh(
        tmp_path,
        tag="v9.9.9rc1",
        draft=False,
        prerelease=True,
    )

    assert result.returncode != 0
    assert "non-Draft" in result.stderr
    for mutating_call in (
        "release create",
        "release edit",
        "release delete-asset",
        "release upload",
    ):
        assert mutating_call not in calls


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="The release upload Bash step runs in the required Ubuntu packaging job.",
)
def test_release_upload_derives_preview_state_from_each_tag(tmp_path: Path) -> None:
    stable_result, stable_calls = _run_release_upload_with_fake_gh(
        tmp_path / "stable",
        tag="v9.9.9",
        draft=True,
        prerelease=False,
    )
    preview_result, preview_calls = _run_release_upload_with_fake_gh(
        tmp_path / "preview",
        tag="v9.9.9rc7",
        draft=True,
        prerelease=True,
    )

    assert stable_result.returncode == 0, stable_result.stderr
    assert preview_result.returncode == 0, preview_result.stderr
    assert "release upload v9.9.9" in stable_calls
    assert "release upload v9.9.9rc7" in preview_calls


@pytest.mark.parametrize(
    ("actual", "expected_summary"),
    [
        ('# changed comment\n[llm]\napi_key = "original-secret"\n', {"changed_paths": []}),
        ('[llm]\napi_key = "replacement-secret"\n', {"changed_paths": ["llm.api_key"]}),
        ('[llm]\napi_key = "invalid-secret', {"invalid_toml": True}),
    ],
)
def test_release_profile_config_diagnostics_omit_values(
    actual: str,
    expected_summary: dict,
) -> None:
    probe = runpy.run_path(".github/scripts/verify-release-profile-preservation.py")
    summary = probe["_config_change_summary"]('[llm]\napi_key = "original-secret"\n', actual)
    parsed = json.loads(summary)

    for key, value in expected_summary.items():
        assert parsed[key] == value
    assert "secret" not in summary
    assert parsed["actual_text_sha256"] != parsed["expected_text_sha256"]


@pytest.mark.parametrize("version", ["0.5.3", "0.5.4", "0.5.7", "0.5.8"])
@pytest.mark.parametrize("started", [False, True])
def test_upgrade_config_snapshot_preserves_known_old_startup_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, started: bool,
) -> None:
    monkeypatch.syspath_prepend(str(Path(".github/scripts").resolve()))
    probe = runpy.run_path(".github/scripts/verify-release-profile-preservation.py")
    home = tmp_path / "profile"
    label = "upgrade-baseline"
    probe["seed_profile"](home, label, baseline_version=version)
    config = probe["_config_text"](home, label)
    if started:
        config = probe["_runtime_config_text"](home)
        if version in {"0.5.7", "0.5.8"}:
            config = config.replace("config_version = 1", "config_version = 2")
        assert probe["_runtime_config_text"](home, baseline_version=version) == config
        if version in {"0.5.3", "0.5.4"}:
            config = config.replace("[llm]", '[sandbox]\nrun_mode = "full"\n\n[llm]')
    (home / "config.toml").write_text(config, encoding="utf-8")
    snapshot = tmp_path / "baseline.json"
    snapshot.write_text(json.dumps({
        "baselineVersion": version, "config": config.replace("\n", "\r\n"),
    }))
    options = {"config_baseline": snapshot, "baseline_version": version}
    probe["verify_profile"](home, label, **options)
    # The candidate's native locale synchronization can persist schema v2.
    candidate = config.replace("config_version = 1", "config_version = 2")
    if not started:
        candidate += '\nconfig_version_unused = 2\n'
        with pytest.raises(AssertionError):
            probe["_verify_runtime_config"](config, candidate)
    else:
        (home / "config.toml").write_text(candidate, encoding="utf-8")
        if candidate != config:
            with pytest.raises(AssertionError, match="config.toml changed"):
                probe["verify_profile"](home, label, **options)
        else:
            probe["verify_profile"](home, label, **options)
        probe["verify_profile"](home, label, allow_runtime_config=True, **options)
    # No config exemption may bypass the existing identity/data checks.
    (home / "workspace/IDENTITY.md").write_text("corrupted", encoding="utf-8")
    with pytest.raises(AssertionError, match="IDENTITY.md"):
        probe["verify_profile"](home, label, allow_runtime_config=True, **options)


@pytest.mark.parametrize("version", ["0.5.3", "0.5.4"])
@pytest.mark.parametrize("mutation", [
    ('model = "opensquilla-release-session-recovery-smoke"', 'model = "wrong"'),
    ('run_mode = "full"', 'run_mode = "safe"'),
    ('run_mode = "full"', 'run_mode = "full"\nextra = true'),
    ('default_locale = "en"', 'default_locale = "zh-Hans"'),
    ("config_version = 1", "config_version = true"),
    ("config_version = 1", "config_version = 999"),
    ("config_version = 1\n", ""),
    ('search_provider = "duckduckgo"', 'search_provider = "changed"'),
])
def test_upgrade_baseline_rejects_protected_mutations(
    tmp_path: Path, mutation: tuple[str, str], version: str,
) -> None:
    probe = runpy.run_path(".github/scripts/verify-release-profile-preservation.py")
    home = tmp_path / "profile"
    label = "upgrade-baseline"
    original = probe["_runtime_config_text"](home) + '\n[sandbox]\nrun_mode = "full"\n'
    changed = original.replace(*mutation)
    with pytest.raises(AssertionError):
        probe["_verify_runtime_config"](original, changed)
    if mutation[1] == "":
        return  # An old client is allowed not to have written its schema stamp yet.
    snapshot = tmp_path / "baseline.json"
    snapshot.write_text(json.dumps({"baselineVersion": version, "config": changed}))
    with pytest.raises(AssertionError, match="protected config"):
        probe["_upgrade_config_baseline"](home, label, snapshot, version)


@pytest.mark.parametrize("version", ["0.5.3", "0.5.4"])
def test_upgrade_candidate_cannot_add_or_remove_old_sandbox_mode(
    tmp_path: Path, version: str,
) -> None:
    probe = runpy.run_path(".github/scripts/verify-release-profile-preservation.py")
    config = probe["_runtime_config_text"](tmp_path, baseline_version=version)
    stamped = config + '\n[sandbox]\nrun_mode = "full"\n'
    snapshot = tmp_path / "baseline.json"
    for before, after in ((config, stamped), (stamped, config)):
        snapshot.write_text(json.dumps({"baselineVersion": version, "config": before}))
        baseline = probe["_upgrade_config_baseline"](tmp_path, "upgrade", snapshot, version)
        with pytest.raises(AssertionError, match="protected values"):
            probe["_verify_runtime_config"](baseline, after)


@pytest.mark.parametrize("version", ["0.5.7", "0.5.8"])
@pytest.mark.parametrize("mutation", [
    ("config_version = 2", "config_version = 1"),
    ("config_version = 2", "config_version = 3"),
    ("config_version = 2", 'config_version = 2\n[sandbox]\nrun_mode = "full"'),
    ('model = "opensquilla-release-session-recovery-smoke"', 'model = "wrong"'),
    ('default_locale = "en"', 'default_locale = "zh-Hans"'),
    ("enabled = false", "enabled = true"),
])
def test_previous_stable_baseline_rejects_protected_startup_mutations(
    tmp_path: Path, mutation: tuple[str, str], version: str,
) -> None:
    probe = runpy.run_path(".github/scripts/verify-release-profile-preservation.py")
    home = tmp_path / "profile"
    label = "previous-stable-baseline"
    original = probe["_runtime_config_text"](home).replace(
        "config_version = 1", "config_version = 2",
    )
    snapshot = tmp_path / "baseline.json"
    snapshot.write_text(json.dumps({
        "baselineVersion": version, "config": original.replace(*mutation),
    }))

    with pytest.raises(AssertionError, match="protected config"):
        probe["_upgrade_config_baseline"](home, label, snapshot, version)


def test_downloaded_upgrade_audits_upload_failure_diagnostics_only() -> None:
    workflow = yaml.safe_load(Path(".github/workflows/wheelhouse-release.yml").read_text())
    for platform in ("macos", "windows"):
        steps = workflow["jobs"][f"audit-downloaded-{platform}-release"]["steps"]
        upload = next(s for s in steps if s.get("uses") == "actions/upload-artifact@v4")
        assert upload["if"] == "failure()"
        assert "logs/**" in upload["with"]["path"]
        assert "config.toml" not in upload["with"]["path"]
        assert "sessions.db" not in upload["with"]["path"]
    smoke = Path("desktop/electron/scripts/test-packaged-session-recovery.mjs").read_text()
    assert (
        "'candidate Desktop Gateway readiness',\n    DESKTOP_GATEWAY_STARTUP_TIMEOUT_MS,"
        in smoke
    )
    assert "status: connection.status, error: connection.error ?? null" in smoke
    assert "assert.equal(lastGatewayConnection?.status, 'ready'" in smoke
    windows = Path(".github/scripts/verify-release-windows-upgrade.ps1").read_text()
    macos = Path(".github/scripts/verify-release-macos-real-update.sh").read_text()
    assert "-ne $configBeforeUninstall" in windows
    assert 'cmp "${profile}/config.toml" "${sandbox}/before-uninstall-config.toml"' in macos


@pytest.mark.parametrize("signed_seed", [False, True])
@pytest.mark.parametrize(
    "variant", ["seed", "migrated", "partial-migration", "comment", "identity", "external"]
)
def test_signed_retained_preservation_accepts_only_exact_seed_or_migration(
    tmp_path: Path, variant: str, signed_seed: bool
) -> None:
    probe_path = Path(".github/scripts/verify-release-profile-preservation.py")
    probe = runpy.run_path(str(probe_path))
    home = tmp_path / "profile"
    external = tmp_path / "external"
    label = "signed-retained-contract"
    probe["seed_profile"](home, label, external_root=external, signed_retained=signed_seed)
    config = home / "config.toml"
    if variant == "migrated":
        config.write_text(
            probe["_runtime_config_text"](home, signed_retained=signed_seed), encoding="utf-8"
        )
    elif variant == "partial-migration":
        config.write_text("config_version = 1\n" + config.read_text(), encoding="utf-8")
    elif variant == "comment":
        config.write_text(config.read_text() + "\n# unexpected edit\n", encoding="utf-8")
    elif variant == "identity":
        (home / "workspace" / "IDENTITY.md").write_text("changed", encoding="utf-8")
    elif variant == "external":
        (external / "git" / "git-sentinel.bin").write_bytes(b"changed")
    argv = [
        sys.executable,
        str(probe_path),
        "verify-signed-retained",
        "--home",
        str(home),
        "--label",
        label,
        "--external-root",
        str(external),
    ]
    result = subprocess.run(argv, capture_output=True, text=True, check=False)
    assert result.returncode == (0 if variant in {"seed", "migrated"} else 1), result.stderr
    if variant in {"seed", "migrated"}:
        # The new operation must not broaden either original installer check.
        argv[2] = "verify-runtime" if variant == "seed" else "verify"
        legacy = subprocess.run(argv, capture_output=True, text=True, check=False)
        assert legacy.returncode == 1


def test_signed_v058_profile_requires_config_v2_and_history_after_upgrade(tmp_path: Path) -> None:
    script = Path(".github/scripts/verify-release-profile-preservation.py")
    home = tmp_path / "profile"
    args = ["--home", str(home), "--label", "v058", "--baseline-version", "0.5.8"]
    subprocess.run([sys.executable, str(script), "seed-signed-retained", *args], check=True)
    verify = [sys.executable, str(script), "verify-signed-retained", *args]
    subprocess.run(verify, check=True)

    config = home / "config.toml"
    runtime = runpy.run_path(str(script))["_runtime_config_text"]
    config.write_text(runtime(home, signed_retained=True), encoding="utf-8")
    invalid = subprocess.run(verify, capture_output=True, text=True)
    assert invalid.returncode == 1 and "config.toml changed" in invalid.stderr
    config.write_text(
        runtime(home, signed_retained=True, baseline_version="0.5.8"), encoding="utf-8",
    )
    subprocess.run(verify, check=True)
    migration_id = "V050__usage_task_attribution"
    with closing(sqlite3.connect(home / "state/sessions.db")) as db:
        assert db.execute("SELECT count(*) FROM _yoyo_migration").fetchone() == (51,)
        db.execute("DELETE FROM _yoyo_migration WHERE migration_id = ?", (migration_id,))
        db.commit()
    incomplete = subprocess.run(verify, capture_output=True, text=True)
    assert incomplete.returncode == 1 and migration_id in incomplete.stderr


def test_release_profile_preservation_probe_covers_identity_config_and_chat_db(
    tmp_path: Path,
) -> None:
    probe = Path(".github/scripts/verify-release-profile-preservation.py")
    home = tmp_path / "Application Support" / "OpenSquilla" / "opensquilla"
    external_root = tmp_path / "synthetic-system-tools"
    external_scope = ["--external-root", str(external_root)]
    label = "contract-probe"

    subprocess.run(
        [
            sys.executable,
            str(probe),
            "seed",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    verified = subprocess.run(
        [
            sys.executable,
            str(probe),
            "verify",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    assert "profile preservation verified" in verified.stdout
    runtime_sentinel = (
        home
        / "state"
        / "runtime-packs"
        / "v1"
        / "packages"
        / "preservation-sentinel"
        / "payload.bin"
    )
    assert runtime_sentinel.read_bytes() == b"synthetic retained Runtime Pack payload\n"
    for component, expected in {
        "python": b"synthetic external Python sentinel\n",
        "node": b"synthetic external Node.js sentinel\n",
        "git": b"synthetic external Git sentinel\n",
    }.items():
        assert (
            external_root / component / f"{component}-sentinel.bin"
        ).read_bytes() == expected
    config_text = (home / "config.toml").read_text(encoding="utf-8")
    assert 'provider = "ollama"' in config_text
    assert 'model = "opensquilla-release-session-recovery-smoke"' in config_text
    assert 'base_url = "http://127.0.0.1:11434"' in config_text
    assert "[squilla_router]\nenabled = false" in config_text
    with sqlite3.connect(home / "state" / "sessions.db") as connection:
        long_session = connection.execute(
            """
            SELECT sessions.session_key, COUNT(transcript_entries.id)
            FROM sessions
            JOIN transcript_entries USING (session_key)
            GROUP BY sessions.session_key
            """
        ).fetchone()
        last_message = connection.execute(
            """
            SELECT content
            FROM transcript_entries
            ORDER BY created_at DESC, id DESC
            LIMIT 1
            """
        ).fetchone()
    assert long_session == (
        "agent:main:webchat:release-recovery-long-session",
        320,
    )
    assert last_message == ("Synthetic retained history message 0320 (contract-probe)",)

    runtime_config = (
        f"state_dir = {json.dumps(str(home / 'state'))}\n"
        f"workspace_dir = {json.dumps(str(home / 'workspace'))}\n"
        'search_provider = "duckduckgo"\n'
        "config_version = 1\n"
        "\n"
        "[llm]\n"
        'provider = "ollama"\n'
        'model = "opensquilla-release-session-recovery-smoke"\n'
        'base_url = "http://127.0.0.1:11434"\n'
        "\n"
        "[squilla_router]\n"
        "enabled = false\n"
        "\n"
        "[llm_ensemble]\n"
        "enabled = false\n"
        "\n"
        "[privacy]\n"
        "disable_network_observability = false\n"
        "\n"
        "[control_ui]\n"
        'default_locale = "en"\n'
    )
    (home / "config.toml").write_text(runtime_config, encoding="utf-8", newline="")
    runtime_verified = subprocess.run(
        [
            sys.executable,
            str(probe),
            "verify-runtime",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    assert "profile preservation verified after runtime migration" in runtime_verified.stdout
    install_phase_rejected = subprocess.run(
        [
            sys.executable,
            str(probe),
            "verify",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=False,
        text=True,
        capture_output=True,
    )
    assert install_phase_rejected.returncode != 0
    assert "during installation" in install_phase_rejected.stderr
    assert '"changed_paths": ["config_version", "control_ui.default_locale"]' in (
        install_phase_rejected.stderr
    )
    assert '"expected_text_sha256"' in install_phase_rejected.stderr
    assert '"actual_text_sha256"' in install_phase_rejected.stderr

    (home / "config.toml").write_text(config_text, encoding="utf-8", newline="")

    reseed = subprocess.run(
        [
            sys.executable,
            str(probe),
            "seed",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=False,
        text=True,
        capture_output=True,
    )
    assert reseed.returncode != 0
    assert "refusing to overwrite" in reseed.stderr

    identity = home / "workspace" / "IDENTITY.md"
    identity.write_text("changed\n", encoding="utf-8")
    rejected = subprocess.run(
        [
            sys.executable,
            str(probe),
            "verify",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=False,
        text=True,
        capture_output=True,
    )
    assert rejected.returncode != 0
    assert "IDENTITY.md" in rejected.stderr

    identity.write_text(f"# Synthetic {label} identity sentinel\n", encoding="utf-8")
    with sqlite3.connect(home / "state" / "sessions.db") as connection:
        connection.execute("UPDATE release_preservation_chat SET body = 'changed'")
    rejected = subprocess.run(
        [
            sys.executable,
            str(probe),
            "verify",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=False,
        text=True,
        capture_output=True,
    )
    assert rejected.returncode != 0
    assert "sessions.db retained-chat row changed" in rejected.stderr

    with sqlite3.connect(home / "state" / "sessions.db") as connection:
        connection.execute(
            "UPDATE release_preservation_chat SET body = ?",
            (f"synthetic retained chat ({label})",),
        )
        connection.execute(
            """
            UPDATE transcript_entries
            SET content = 'changed'
            WHERE message_id = 'release-recovery-message-0320'
            """
        )
    rejected = subprocess.run(
        [
            sys.executable,
            str(probe),
            "verify",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=False,
        text=True,
        capture_output=True,
    )
    assert rejected.returncode != 0
    assert "last long-session message changed" in rejected.stderr

    with sqlite3.connect(home / "state" / "sessions.db") as connection:
        connection.execute(
            """
            UPDATE transcript_entries
            SET content = ?
            WHERE message_id = 'release-recovery-message-0320'
            """,
            ("Synthetic retained history message 0320 (contract-probe)",),
        )

    async def migrate_and_read_long_session() -> tuple[int, str]:
        from opensquilla.session.storage import SessionStorage

        storage = await SessionStorage.open(str(home / "state" / "sessions.db"))
        try:
            entries = await storage.get_canonical_transcript(
                "release-recovery-long-session"
            )
            return len(entries), entries[-1].content or ""
        finally:
            await storage.close()

    migrated_count, migrated_last_message = asyncio.run(migrate_and_read_long_session())
    assert migrated_count == 320
    assert migrated_last_message == "Synthetic retained history message 0320 (contract-probe)"
    migrated_verified = subprocess.run(
        [
            sys.executable,
            str(probe),
            "verify",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    assert "profile preservation verified" in migrated_verified.stdout

    external_git_sentinel = external_root / "git" / "git-sentinel.bin"
    external_git_sentinel.write_bytes(b"changed\n")
    sentinel_rejected = subprocess.run(
        [
            sys.executable,
            str(probe),
            "verify",
            "--home",
            str(home),
            "--label",
            label,
            *external_scope,
        ],
        check=False,
        text=True,
        capture_output=True,
    )
    assert sentinel_rejected.returncode != 0
    assert "external system git sentinel" in sentinel_rejected.stderr


def test_release_workflow_gates_built_and_downloaded_installers_on_profile_retention() -> None:
    workflow = Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")
    mac_helper = Path(".github/scripts/verify-release-macos-upgrade.sh").read_text(encoding="utf-8")
    windows_helper = Path(".github/scripts/verify-release-windows-upgrade.ps1").read_text(
        encoding="utf-8"
    )
    update_banner_smoke = Path(
        "desktop/electron/scripts/test-packaged-update-banner.mjs"
    ).read_text(encoding="utf-8")
    session_recovery_smoke = Path(
        "desktop/electron/scripts/test-packaged-session-recovery.mjs"
    ).read_text(encoding="utf-8")
    session_recovery_rpc = Path(
        "desktop/electron/scripts/session-recovery-rpc-evidence.mjs"
    ).read_text(encoding="utf-8")
    packaged_smoke_helpers = Path(
        "desktop/electron/scripts/packaged-smoke-helpers.mjs"
    ).read_text(encoding="utf-8")
    probe = Path(".github/scripts/verify-release-profile-preservation.py").read_text(
        encoding="utf-8"
    )

    mac_build = workflow[
        workflow.index("  build-desktop-macos:") : workflow.index("  build-desktop-windows:")
    ]
    windows_build = workflow[
        workflow.index("  build-desktop-windows:") : workflow.index("  publish-release:")
    ]
    assert "verify-release-macos-upgrade.sh" in mac_build
    assert "verify-release-windows-upgrade.ps1" in windows_build
    assert "-VerifyLongRunningUpdateBanner" in windows_build
    assert mac_build.index("verify-release-macos-upgrade.sh") < mac_build.index(
        "Upload macOS Electron artifacts"
    )
    assert windows_build.index("verify-release-windows-upgrade.ps1") < windows_build.index(
        "Upload Windows Electron artifacts"
    )

    for artifact in (
        "config.toml",
        "IDENTITY.md",
        "USER.md",
        "SOUL.md",
        "MEMORY.md",
        "sessions.db",
        "PRAGMA quick_check",
        "synthetic retained chat",
        "LONG_SESSION_MESSAGE_COUNT = 320",
        "agent:main:webchat:release-recovery-long-session",
        "agent:main:webchat:release-recovery-switch-session",
    ):
        assert artifact in probe
    for helper in (mac_helper, windows_helper):
        assert "v0.5.3" in helper
        assert "recovery inspect" in helper
        assert "verify-release-profile-preservation.py" in helper
        assert "workspace" in helper
        assert "state" in helper
        assert "--label" in helper
        assert "test-packaged-session-recovery.mjs" in helper
        assert "--session-key" in helper
        assert "--switch-session-key" in helper

    assert "runtime/developer/darwin-arm64" in mac_helper
    assert "test ! -e \"${candidate_runtime}/developer\"" in mac_helper
    assert "resources\\runtime\\developer\\windows-x64" in windows_helper
    assert "retained bundled developer runtimes" in windows_helper

    assert "test-packaged-update-banner.mjs" in windows_helper
    assert "if ($VerifyLongRunningUpdateBanner)" in windows_helper
    assert windows_helper.index("$launched = Start-Process") < windows_helper.index(
        "if ($VerifyLongRunningUpdateBanner)"
    )
    assert "OPENSQUILLA_UPDATE_CHECK_ENDPOINT" in update_banner_smoke
    assert "schemaVersion: 1" in update_banner_smoke
    assert "baseVersion" in update_banner_smoke
    assert "tag_name" not in update_banner_smoke
    assert "visibilitychange" in update_banner_smoke
    assert "requestCount, 1" in update_banner_smoke
    assert "OPENSQUILLA_PRIVACY_DISABLE_NETWORK_OBSERVABILITY" in update_banner_smoke
    assert "writeSyntheticUpdateCache(privacyUserDataDir, baseVersion, 0)" in update_banner_smoke
    assert "writeSyntheticCanonicalWorkspace(privacyUserDataDir)" in update_banner_smoke
    assert update_banner_smoke.index(
        "writeSyntheticCanonicalWorkspace(privacyUserDataDir)"
    ) < update_banner_smoke.index("privacyApp = await launchCandidate(")
    assert "GITHUB_ACTIONS: '0'" in update_banner_smoke
    assert "launchPackagedCandidate" in update_banner_smoke
    assert "desktop-credential.json" in packaged_smoke_helpers
    assert "_electron as electron" in packaged_smoke_helpers

    for method in (
        "chat.history", "sessions.messages.subscribe", "sessions.messages.snapshot.read",
    ):
        assert method in session_recovery_rpc
    assert "createSessionRecoveryFault(sessionKey)" in session_recovery_smoke
    for contract in (
        "connectToServer()",
        "chat-session-load-state",
        'data-recovery-state=\"history-error\"',
        'data-recovery-state=\"live-degraded\"',
        "automatic recovery must not navigate the page",
        "automatic recovery must preserve the original composer instance",
        "automatic recovery must not move focus away from the draft",
        "composer.isEditable()",
        "sendButton.isDisabled()",
        "expectedLastMessage",
        "healthyNavigationSocketIds.size",
        "assertConcurrentRecoveryTransport",
        "socketPolicies.get(recoverySocketIndex)?.concurrent_history_reads",
        "newSocketCount: nextSocketIndex - recoverySocketCountBaseline",
        "closeCount: physicalCloseCount - recoveryCloseCountBaseline",
        "const terminalTransport = recoveryTransportSample()",
        "const recoveredTransport = recoveryTransportSample()",
        "processIdentity = await captureElectronProcessIdentity(app)",
        "await cleanupPackagedFirstSend({",
        "processesAfterCleanup: electronProcessSnapshot(processIdentity)",
        "runError ??= error",
    ):
        assert contract in session_recovery_smoke
    # Recovery must be observed through product-owned retries, not initiated
    # by clicking the legacy manual control in the acceptance fixture.
    assert "chat-session-recovery-retry" not in session_recovery_smoke
    automatic_recovery = session_recovery_smoke[
        session_recovery_smoke.index("  injectHang = false") :
        session_recovery_smoke.index("  const recoveredTransport = recoveryTransportSample()")
    ]
    for manual_action in (".click(", ".reload(", ".goto(", ".focus("):
        assert manual_action not in automatic_recovery
    assert "page.clock" not in session_recovery_smoke
    assert "app?.close().catch" not in session_recovery_smoke
    assert "unrouteBeforeQuit:" not in session_recovery_smoke
    assert "deferQuit:" not in session_recovery_smoke
    assert session_recovery_smoke.index("await cleanupPackagedFirstSend({") < (
        session_recovery_smoke.index("if (runError) throw runError")
    ) < session_recovery_smoke.index("console.log(JSON.stringify({")
    assert "OPENSQUILLA_TESTING: '0'" in session_recovery_smoke
    assert "verify-runtime" not in mac_helper
    assert "verify-runtime" not in windows_helper
    assert mac_helper.count("verify --home") == 3
    assert windows_helper.count("verify --home") == 3

    mac_audit = workflow[
        workflow.index("  audit-downloaded-macos-release:") : workflow.index(
            "  audit-downloaded-windows-release:"
        )
    ]
    windows_audit = workflow[workflow.index("  audit-downloaded-windows-release:") :]
    for audit in (mac_audit, windows_audit):
        assert "needs: prestage-draft-updater-assets" in audit
        assert "contents: write" in audit  # Required to read unpublished Drafts.
        assert "gh release download" in audit
        assert "SHA256SUMS" in audit
        assert "isDraft" in audit
        assert "actions/setup-node@v4" in audit
        assert "desktop/electron/package-lock.json" in audit
        assert "working-directory: desktop/electron" in audit
        assert audit.index("npm ci") < audit.index("npm run build")
        assert audit.index("npm run build") < audit.index(
            "await import('./scripts/packaged-first-send-cleanup.mjs')"
        ) < audit.index("verify-release-", audit.index("npm ci"))
    assert "codesign --verify --deep --strict" in mac_audit
    assert "spctl -a -vv -t exec" in mac_audit
    assert "xcrun stapler validate" in mac_audit
    assert "@electron/asar@3.4.1 extract-file" in mac_audit
    assert "verify-release-macos-real-update.sh" in mac_audit
    assert "Get-FileHash -Algorithm SHA256" in windows_audit
    assert "verify-release-windows-upgrade.ps1" in windows_audit


def test_release_mirror_allows_full_hour_for_cross_cloud_uploads() -> None:
    workflow = yaml.safe_load(
        Path(".github/workflows/mirror-release-to-oss.yml").read_text(encoding="utf-8")
    )

    assert workflow["jobs"]["mirror-release-assets"]["timeout-minutes"] == 60


def test_release_workflow_prestages_draft_without_advancing_channels() -> None:
    workflow_text = Path(".github/workflows/wheelhouse-release.yml").read_text(
        encoding="utf-8"
    )
    workflow = yaml.safe_load(workflow_text)
    prestage = workflow["jobs"]["prestage-draft-updater-assets"]
    assert prestage["needs"] == ["publish-release", "audit-existing-source"]
    assert prestage["environment"] == "desktop-release-oss-prestage"
    assert (
        prestage["env"]["OSS_ACCESS_KEY_ID"]
        == "${{ secrets.ALIYUN_OSS_ACCESS_KEY_ID }}"
    )
    assert (
        prestage["env"]["OSS_ACCESS_KEY_SECRET"]
        == "${{ secrets.ALIYUN_OSS_ACCESS_KEY_SECRET }}"
    )
    mirror = yaml.safe_load(
        Path(".github/workflows/mirror-release-to-oss.yml").read_text(encoding="utf-8")
    )["jobs"]["mirror-release-assets"]
    for key in ("OSS_ACCESS_KEY_ID", "OSS_ACCESS_KEY_SECRET"):
        assert prestage["env"][key] == mirror["env"][key]
    mirror_workflow = yaml.safe_load(
        Path(".github/workflows/mirror-release-to-oss.yml").read_text(encoding="utf-8")
    )
    assert prestage["concurrency"] == mirror_workflow["concurrency"]
    assert prestage["concurrency"]["cancel-in-progress"] is False
    assert "ALIYUN_OSS_PRESTAGE_ACCESS_KEY" not in workflow_text
    assert 'release["isDraft"] is True' in workflow_text
    assert 'ALIYUN_OSS_BUCKET}" == "opensquilla-releases"' in workflow_text
    assert 'OSS_REGION}" == "cn-beijing"' in workflow_text
    assert "build-draft-rehearsal" in workflow_text
    assert "prestage-release-to-oss.sh" in workflow_text
    assert "get-bucket-versioning" in workflow_text
    assert 'versioning_endpoint="oss-${OSS_REGION}.aliyuncs.com"' in workflow_text
    assert "--addressing-style virtual" in workflow_text
    assert "decoder.raw_decode" in workflow_text
    assert '{"enabled", "suspended"}' in workflow_text
    assert "existing-object SHA256" in workflow_text
    assert "post-upload byte verification" in workflow_text
    assert prestage["steps"][-1]["name"] == "Upload loopback-only updater rehearsal manifest"

    script = Path(".github/scripts/prestage-release-to-oss.sh").read_text(encoding="utf-8")
    assert 'forbid_overwrite="true"' in script
    assert "verify_immutable_object" in script
    assert "--parallel 64" in script
    assert "--copy-source" in script
    assert '"${repair_mode}" == "1"' in script
    assert "versioned PutObject" in script
    assert '--body "file://${source_path}"' in script
    assert '"${ossutil_bin}" "${options[@]}"' in script
    assert '--forbid-overwrite "${forbid_overwrite}"' in script
    assert ".upload-staging/" in script
    assert "OPENSQUILLA_ALLOW_IMMUTABLE_REPAIR" in script
    assert "Immutable repair mode is restricted to v0.5.8" in script
    assert (
        'if [[ "${repair_mode}" != "1" ]] && object_exists "${dest_prefix}/${name}"; then'
        in script
    )
    assert (
        'if [[ "${repair_mode}" != "1" ]] && object_exists "${object}" \\' in script
    )
    assert 'ALIYUN_OSS_PREFIX_NORMALIZED}" != "releases"' in script
    assert "/channels/" not in script
    assert 'mirror_root}/latest' not in script
    assert "stable.json" not in script

    driver = Path("desktop/electron/scripts/test-packaged-real-update-flow.mjs").read_text(
        encoding="utf-8"
    )
    for contract in (
        "OPENSQUILLA_DESKTOP_UPDATE_CHANNEL_ROOT",
        "OPENSQUILLA_DESKTOP_UPDATE_SOURCE: requireSourceFallback ? 'github' : 'oss'",
        "const requireSourceFallback = downloadSourceMode === 'github-to-oss'",
        "--download-source-mode requires signed-handoff download mode",
        "checkForUpdates()",
        "downloadUpdate()",
        "relaunchToUpdate()",
        "installer reported success while the official v${baselineVersion} process remained live",
    ):
        assert contract in driver

    windows_gate = Path(".github/scripts/verify-release-windows-upgrade.ps1").read_text(
        encoding="utf-8"
    )
    assert "GetVersionInfo($app)).ProductVersion" in windows_gate
    assert '"the rehearsed version $expectedInstalledVersion."' in windows_gate
    assert "--external-root $externalSentinels" in windows_gate
    assert "NSIS upgrade is not transactional after the old uninstaller" in windows_gate
    assert "does not claim transactional rollback" in workflow_text


def test_manual_release_workflow_without_a_tag_only_uploads_aggregate_artifacts() -> None:
    workflow = yaml.safe_load(
        Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")
    )
    publish_steps = workflow["jobs"]["publish-release"]["steps"]
    aggregate = next(
        step for step in publish_steps if step["name"] == "Upload aggregate workflow artifact"
    )
    github_upload = next(
        step for step in publish_steps if step["name"] == "Upload to GitHub Release"
    )

    assert "if" not in aggregate
    assert "github.event.inputs.tag != ''" in github_upload["if"]
    for job_name in ("build-desktop-macos", "build-desktop-windows"):
        steps = workflow["jobs"][job_name]["steps"]
        test_package_catalog = next(
            step
            for step in steps
            if step["name"] == "Verify test-package runtime-pack catalog"
        )
        release_catalog = next(
            step
            for step in steps
            if step["name"] == "Verify finalized runtime-pack catalog"
        )
        assert test_package_catalog["if"] == "${{ env.RELEASE_TAG == '' }}"
        assert test_package_catalog["run"].endswith("--source")
        assert release_catalog["if"] == "${{ env.RELEASE_TAG != '' }}"
        assert release_catalog["run"].endswith("--release-source")
    for job_name in (
        "prestage-draft-updater-assets",
        "audit-downloaded-macos-release",
        "audit-downloaded-windows-release",
    ):
        assert "github.event.inputs.tag != ''" in workflow["jobs"][job_name]["if"]


def test_release_workflow_hydrates_and_smokes_desktop_router_runtime() -> None:
    workflow = Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")

    for job_name in ["build-desktop-macos", "build-desktop-windows"]:
        start = workflow.index(f"  {job_name}:")
        end = len(workflow)
        for next_job in ["build-desktop-windows", "publish-release"]:
            marker = f"\n  {next_job}:"
            pos = workflow.find(marker, start + 1)
            if pos != -1:
                end = min(end, pos)
        job = workflow[start:end]
        assert "lfs: true" in job
        includes = re.search(r'git lfs pull --include="([^\"]+)"', job)
        assert includes is not None
        assert {
            "src/opensquilla/squilla_router/models/**",
            "src/opensquilla/squilla_router/lightgbm_model/assets/**",
        }.issubset(includes.group(1).split(","))
        assert job.index("validate_artifacts()") < job.index("npm run build:gateway")
        assert "npm run build:gateway" in job
        assert "npm run verify:package" in job
        assert "npm run verify:gateway-smoke" in job
        assert 'OPENSQUILLA_REQUIRE_PACKAGED_GATEWAY_SMOKE: "1"' in job
        if job_name == "build-desktop-macos":
            assert 'OPENSQUILLA_GATEWAY_SMOKE_TIMEOUT_MS: "240000"' in job
        else:
            assert "OPENSQUILLA_GATEWAY_SMOKE_TIMEOUT_MS" not in job


def test_release_workflow_keeps_macos_signing_identity_auto_selected() -> None:
    workflow = Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")
    mac_step = workflow.split("- name: Build signed macOS installer", 1)[1].split(
        "- name: Verify Electron package", 1
    )[0]

    assert "CSC_LINK: ${{ secrets.MAC_CSC_LINK }}" in mac_step
    assert "CSC_KEY_PASSWORD: ${{ secrets.MAC_CSC_KEY_PASSWORD }}" in mac_step
    assert "APPLE_ID: ${{ secrets.APPLE_ID }}" in mac_step
    assert "CSC_NAME" not in mac_step
    assert "GH_TOKEN" not in mac_step


def test_release_workflow_signs_windows_with_pinned_digicert_policy() -> None:
    workflow = Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")
    windows_job = workflow.split("  build-desktop-windows:", 1)[1].split(
        "\n  publish-release:", 1
    )[0]
    windows_step = windows_job.split("- name: Build signed Windows installer", 1)[1].split(
        "- name: Verify Electron package", 1
    )[0]

    assert "environment:" in windows_job
    assert "name: windows-code-signing" in windows_job
    assert "${{ secrets.SM_HOST }}" in windows_job
    assert "${{ secrets.SM_API_KEY }}" in windows_job
    assert "${{ secrets.SM_CLIENT_CERT_FILE_B64 }}" in windows_job
    assert "${{ secrets.SM_CLIENT_CERT_PASSWORD }}" in windows_job
    assert "node scripts/build-signed-windows.cjs" in windows_step
    assert ".github/scripts/verify-windows-signatures.ps1" in windows_job
    assert "windows certsync" in windows_job
    assert "Remove DigiCert client authentication material" in windows_job
    assert 'CSC_IDENTITY_AUTO_DISCOVERY: "false"' not in windows_step
    assert not Path("desktop/electron/electron-builder.release.cjs").exists()

    signing_policy = json.loads(
        Path(".github/signing/windows-signing-policy.json").read_text(encoding="utf-8")
    )
    assert signing_policy["schemaVersion"] == 1
    assert signing_policy["certificateSha1"] == "CBF0846AB04712002132A2991F57416639B70AF3"
    assert signing_policy["publisherSubjectContains"] == (
        "Beijing TokenRhythm Technologies Co., Ltd."
    )
    assert signing_policy["timestampUrl"] == "http://timestamp.digicert.com"

    for env_name in [
        "OPENSQUILLA_WINDOWS_AZURE_SIGNING",
        "AZURE_TENANT_ID",
        "AZURE_CLIENT_ID",
        "AZURE_CLIENT_SECRET",
        "AZURE_TRUSTED_SIGNING_PUBLISHER_NAME",
        "AZURE_TRUSTED_SIGNING_ENDPOINT",
        "AZURE_TRUSTED_SIGNING_ACCOUNT_NAME",
        "AZURE_TRUSTED_SIGNING_CERTIFICATE_PROFILE_NAME",
    ]:
        assert env_name not in windows_step

    assert "azureSignOptions" not in workflow
    assert "forceCodeSigning: true" not in workflow
    assert "timestampRfc3161: 'http://timestamp.acs.microsoft.com'" not in workflow


def test_release_docs_describe_signed_windows_policy() -> None:
    readme = Path("README.md").read_text(encoding="utf-8")
    releases = Path("RELEASES.md").read_text(encoding="utf-8")
    release_notes = Path(f"docs/releases/{CURRENT_VERSION}.md").read_text(encoding="utf-8")
    signing_policy = Path("docs/code-signing-policy.md").read_text(encoding="utf-8")
    privacy_policy = Path("PRIVACY.md").read_text(encoding="utf-8")

    assert "Code signing policy:" in readme
    assert "v0.5.4 Windows installer remains unsigned" in readme
    assert f"{CURRENT_VERSION} Windows installer is Authenticode signed" in readme
    assert "must Authenticode sign each new installer" in releases
    assert "Release Assets workflow signs new Windows builds" in signing_policy
    assert "windows-code-signing" in signing_policy
    assert "[`PRIVACY.md`](../PRIVACY.md)" in signing_policy
    assert "[@Open-Squilla](https://github.com/Open-Squilla)" in signing_policy
    assert "Initial Windows signing environment approvers" in signing_policy
    assert "network observability" in signing_policy

    for text in [readme, releases, release_notes]:
        assert "code-signing-policy.md" in text

    assert "Windows desktop installer is Authenticode signed" in release_notes

    assert "PRIVACY.md" in readme
    assert "THIRD_PARTY_NOTICES.md" in readme
    assert "### Reliability diagnostics" in privacy_policy
    assert "### Product and growth analytics" in privacy_policy
    assert "streams the selected installer" in privacy_policy
    assert "OPENSQUILLA_TELEMETRY_DISABLED=true" in privacy_policy
    assert "future signing plan" not in readme


def test_release_docs_warn_rc3_users_to_upgrade_in_place() -> None:
    readmes = [
        Path("README.md"),
        Path("README.zh-Hans.md"),
        Path("README.ja.md"),
        Path("README.fr.md"),
        Path("README.de.md"),
        Path("README.es.md"),
    ]
    for path in readmes:
        text = path.read_text(encoding="utf-8")
        assert "RC3" in text, path
        assert "RC4" in text, path
        assert r"%APPDATA%\OpenSquilla" in text, path

    releases = Path("RELEASES.md").read_text(encoding="utf-8")
    current_notes = Path(f"docs/releases/{CURRENT_VERSION}.md").read_text(encoding="utf-8")
    assert "must install the\nnew version directly over the existing installation" in releases
    assert "must not uninstall RC3\nfirst" in releases
    assert "deleteAppDataOnUninstall=false" in releases
    assert "must not\n> uninstall that build first" in current_notes


def test_privacy_docs_describe_network_observability_controls() -> None:
    docs = {
        "README.md": Path("README.md").read_text(encoding="utf-8"),
        "README.zh-Hans.md": Path("README.zh-Hans.md").read_text(encoding="utf-8"),
        "PRIVACY.md": Path("PRIVACY.md").read_text(encoding="utf-8"),
        "RELEASES.md": Path("RELEASES.md").read_text(encoding="utf-8"),
        f"docs/releases/{CURRENT_VERSION}.md": Path(
            f"docs/releases/{CURRENT_VERSION}.md"
        ).read_text(encoding="utf-8"),
        "docs/code-signing-policy.md": Path("docs/code-signing-policy.md").read_text(
            encoding="utf-8"
        ),
    }

    for path, text in docs.items():
        assert "OPENSQUILLA_PRIVACY_DISABLE_NETWORK_OBSERVABILITY=true" in text, path
        assert "disable_network_observability = true" in text, path
        assert "OPENSQUILLA_TELEMETRY_DISABLED=true" in text, path
        assert "OPENSQUILLA_UPDATE_CHECK_DISABLED=true" in text, path

    privacy = docs["PRIVACY.md"]
    normalized_privacy = " ".join(privacy.split())
    assert "V1 statistics run alongside V2." in privacy
    assert (
        "sends `install` on first use and `version_seen` once per new version to `/v1/install`"
    ) in normalized_privacy
    assert (
        "conversation turns, input tokens, output tokens, cached tokens, and cache-write tokens"
    ) in normalized_privacy
    assert (
        "uploads pending completed days to `/v1/usage` at startup and retries hourly"
    ) in normalized_privacy
    assert "The current UTC day is excluded until it ends." in normalized_privacy
    assert "`X-OpenSquilla-Install-Id` provider header remains retired" in normalized_privacy
    assert (
        "`OPENSQUILLA_TELEMETRY_DISABLED=true` remains a hard veto for V1 and V2 statistics"
    ) in normalized_privacy
    assert (
        "`OPENSQUILLA_UPDATE_CHECK_DISABLED=true` disables update checks and, "
        "for compatibility with V1, installation and daily usage uploads; "
        "it does not disable V2 statistics"
    ) in normalized_privacy
    assert "passive update checks" in privacy
    assert "automatic desktop update checks at startup" in privacy
    assert "during long-running app sessions" in privacy
    assert "Manual user-initiated actions may still contact network services" in privacy
    assert "do not bypass the\nunified or legacy opt-out controls" in privacy
    assert "Explicit update-availability checks remain disabled" in docs["README.md"]
    assert "用户显式触发的更新可用性检查也不会绕过它" in docs["README.zh-Hans.md"]
    assert "update-availability checks do not bypass these controls" in docs["RELEASES.md"]


def test_release_docs_describe_channel_aware_long_running_update_checks() -> None:
    releases = Path("RELEASES.md").read_text(encoding="utf-8")

    assert "Stable builds only\noffer newer stable releases" in releases
    assert "a later RC or the final stable release" in releases
    assert "never\njump to a preview on a different base" in releases
    assert "included starting with RC4" in releases
    assert "Windows RC3 still requires a manual, in-place RC4 upgrade" in releases


def _dep_names(specs: list[str]) -> set[str]:
    names: set[str] = set()
    for spec in specs:
        head = spec.strip()
        for sep in ("[", " ", ";", "=", ">", "<", "~", "!"):
            head = head.split(sep, 1)[0]
        if head:
            names.add(head.lower())
    return names


def test_recommended_extra_uses_onnx_tokenizers_without_transformers() -> None:
    config = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    recommended = config["project"]["optional-dependencies"]["recommended"]

    assert any(dep.startswith("onnxruntime") for dep in recommended)
    assert any(dep.startswith("tokenizers") for dep in recommended)
    assert not any(dep.startswith("transformers") for dep in recommended)


def test_default_recommended_install_contract_covers_router_and_channels() -> None:
    config = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    project = config["project"]
    dependencies = _dep_names(project["dependencies"])
    extras = project["optional-dependencies"]
    recommended = _dep_names(extras["recommended"])

    assert {
        "lightgbm",
        "numpy",
        "onnxruntime",
        "scikit-learn",
        "tokenizers",
    } <= recommended
    assert {
        "cryptography",  # WeCom callback crypto
        "dingtalk-stream",
        "httpx",  # Slack, Telegram, Feishu, WeCom HTTP calls
        "lark-oapi",
        "python-telegram-bot",
        "qq-botpy",
        "websockets",  # Discord gateway and Feishu SDK transport
    } <= dependencies
    for alias in ("feishu", "telegram", "dingtalk", "wecom", "qq"):
        assert alias not in extras

    assert "matrix-nio" in "\n".join(extras["matrix"])


def test_core_dependencies_support_default_pptx_skill() -> None:
    config = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))
    dependencies = config["project"]["dependencies"]

    assert any(dep.startswith("python-pptx") for dep in dependencies)


def test_releases_md_exists_and_references_current_and_preview_tags() -> None:
    releases = Path("RELEASES.md")
    assert releases.is_file(), "RELEASES.md must exist at the repository root"
    text = releases.read_text(encoding="utf-8")
    assert CURRENT_TAG in text, f"RELEASES.md must reference the tag '{CURRENT_TAG}'"
    assert HISTORICAL_PREVIEW_TAG in text, (
        f"RELEASES.md must retain the historical tag '{HISTORICAL_PREVIEW_TAG}'"
    )
    assert f"OpenSquilla-{CURRENT_DESKTOP_VERSION}-mac-arm64.dmg" in text
    assert f"OpenSquilla-{CURRENT_DESKTOP_VERSION}-win-x64.exe" in text
    assert "do not publish Windows portable zips" in text
    assert "legacy Windows portable downloads" in text
    assert "separately branded macOS or Linux portable bundles" in text
    assert "macOS `.zip` is the Electron desktop and updater artifact" in text
    assert "macOS portable zips" not in text
    assert "`0.5.0rc5` /\n    `v0.5.0rc5`" in text
    assert "tracks the most recently pushed release tag" in text


def test_changelog_has_current_release_section_and_unreleased() -> None:
    changelog = Path("CHANGELOG.md")
    assert changelog.is_file(), "CHANGELOG.md must exist at the repository root"
    text = changelog.read_text(encoding="utf-8")
    assert f"[{CURRENT_VERSION}]" in text, (
        f"CHANGELOG.md must contain a [{CURRENT_VERSION}] section"
    )
    assert "[Unreleased]" in text, "CHANGELOG.md must retain an [Unreleased] section"


def test_readme_release_install_uses_versioned_assets_and_pinned_wheel() -> None:
    readme = Path("README.md").read_text(encoding="utf-8")

    assert (
        f"releases/download/{CURRENT_TAG}/"
        f"OpenSquilla-{CURRENT_DESKTOP_VERSION}-mac-arm64.dmg" in readme
    )
    assert (
        f"releases/download/{CURRENT_TAG}/"
        f"OpenSquilla-{CURRENT_DESKTOP_VERSION}-win-x64.exe" in readme
    )
    assert "releases/latest/download/OpenSquilla-windows-x64-portable.zip" not in readme
    assert (
        f"releases/download/{CURRENT_TAG}/opensquilla-{CURRENT_VERSION}-py3-none-any.whl" in readme
    )
    assert "opensquilla-latest-py3-none-any.whl" not in readme
    assert "Python wheel installs use versioned wheel filenames" in readme
    assert "Release install commands use published GitHub release assets" in readme


@pytest.mark.parametrize(
    "path",
    [
        Path("README.md"),
        Path("README.zh-Hans.md"),
        Path("README.ja.md"),
        Path("README.fr.md"),
        Path("README.de.md"),
        Path("README.es.md"),
    ],
)
def test_readmes_point_to_canonical_release_notes(path: Path) -> None:
    text = path.read_text(encoding="utf-8")

    assert "[`CHANGELOG.md`](CHANGELOG.md)" in text, path
    assert "[`docs/releases/`](docs/releases/)" in text, path


def test_all_readmes_default_install_paths_to_the_current_preview() -> None:
    wheel_url = f"releases/download/{CURRENT_TAG}/opensquilla-{CURRENT_VERSION}-py3-none-any.whl"
    readmes = [
        Path("README.md"),
        Path("README.zh-Hans.md"),
        Path("README.ja.md"),
        Path("README.fr.md"),
        Path("README.de.md"),
        Path("README.es.md"),
    ]

    oss_latest_assets = (
        "https://opensquilla-releases.oss-cn-beijing.aliyuncs.com/releases/latest/"
        "OpenSquilla-mac-arm64.dmg",
        "https://opensquilla-releases.oss-cn-beijing.aliyuncs.com/releases/latest/"
        "OpenSquilla-win-x64.exe",
    )

    for path in readmes:
        text = path.read_text(encoding="utf-8")
        assert f"OpenSquilla-{CURRENT_DESKTOP_VERSION}-mac-arm64.dmg" in text, path
        assert f"OpenSquilla-{CURRENT_DESKTOP_VERSION}-win-x64.exe" in text, path
        assert all(url in text for url in oss_latest_assets), path
        assert wheel_url in text, path
        assert "ghcr.io/tokenrhythm/opensquilla:latest" in text, path
        assert "0.5.0-Preview-2-Desktop" not in text, path


def test_user_facing_install_docs_use_current_release_wheel() -> None:
    current_wheel_url = (
        f"releases/download/{CURRENT_TAG}/opensquilla-{CURRENT_VERSION}-py3-none-any.whl"
    )
    wheel_url_pattern = re.compile(
        r"releases/download/v(?P<tag_version>[^/]+)/"
        r"opensquilla-(?P<file_version>[^/]+)-py3-none-any\.whl"
    )
    install_docs = [
        Path("README.md"),
        Path("README.product.md"),
        Path("docs/quickstart.md"),
        Path("docs/cli.md"),
        Path("docs/mcp-server.md"),
        Path("docs/operations.md"),
    ]

    for path in install_docs:
        text = path.read_text(encoding="utf-8")
        wheel_urls = list(wheel_url_pattern.finditer(text))

        assert wheel_urls, f"{path} must include a pinned release wheel URL"
        assert current_wheel_url in text, f"{path} must install from {CURRENT_TAG}"
        for match in wheel_urls:
            assert match.group("tag_version") == CURRENT_VERSION
            assert match.group("file_version") == CURRENT_VERSION


def test_release_installers_default_to_current_tag() -> None:
    for path in [Path("install.sh"), Path("install.ps1")]:
        text = path.read_text(encoding="utf-8")
        assert CURRENT_TAG in text
        assert "opensquilla-$releaseVersion-py3-none-any.whl" in text or (
            "opensquilla-${release_version}-py3-none-any.whl" in text
        )
        assert "opensquilla-latest-py3-none-any.whl" not in text


def test_release_workflow_marks_preview_tags_as_prereleases() -> None:
    workflow = Path(".github/workflows/wheelhouse-release.yml").read_text(encoding="utf-8")

    assert "IS_PRERELEASE" in workflow
    assert "--prerelease" in workflow
    assert "OpenSquilla {match.group(1)} Preview {match.group(2)}" in workflow
    assert "0.5+ release assets must not include Windows portable zips" in workflow
    assert "OpenSquilla-windows-x64-portable.zip" not in workflow
    assert "opensquilla-latest-py3-none-any.whl" not in workflow


def test_container_workflow_gates_latest_promotion() -> None:
    workflow = Path(".github/workflows/docker-image.yml").read_text(encoding="utf-8")

    assert 'tags:\n      - "v*"' in workflow
    assert 'tag_version="${GITHUB_REF_NAME#v}"' in workflow
    assert 'project["project"]["version"]' in workflow
    assert "does not match project version" in workflow
    assert "packages: write" in workflow
    assert "platforms: linux/amd64,linux/arm64" in workflow
    assert "type=ref,event=tag" in workflow
    assert "type=raw,value=latest" not in workflow
    assert "provenance: false" in workflow
    assert "OPENSQUILLA_FORBID_PERSONAL_BGM" not in workflow
    assert "most recently pushed release tag" in workflow
    assert '["docker", "buildx", "imagetools", "inspect", image_ref, "--raw"]' in workflow
    assert 'expected = {"linux/amd64", "linux/arm64"}' in workflow
    assert 'docker run --detach --pull=always "${IMAGE_REF}"' in workflow
    assert ".State.Health.Status" in workflow
    assert '[[ "${health}" == "healthy" ]]' in workflow
    assert "docker buildx imagetools create" in workflow

    build = workflow.index("- name: Build multi-arch image")
    verify = workflow.index("- name: Verify pushed manifest platforms")
    smoke = workflow.index("- name: Smoke pushed image HEALTHCHECK")
    promote = workflow.index("- name: Promote verified release image to latest")
    assert build < verify < smoke < promote


def test_historical_040_release_notes_remain_available() -> None:
    notes = Path("docs/releases/0.4.0.md").read_text(encoding="utf-8")

    assert "# OpenSquilla 0.4.0" in notes
    assert "OpenSquilla-0.4.0-mac-arm64.dmg" in notes


def test_current_release_notes_cover_upgrade_and_containers() -> None:
    notes = Path(f"docs/releases/{CURRENT_VERSION}.md").read_text(encoding="utf-8")
    normalized = " ".join(notes.split())

    assert "## Downloads" in notes
    for name in (
        f"OpenSquilla-{CURRENT_DESKTOP_VERSION}-mac-arm64.dmg",
        f"OpenSquilla-{CURRENT_DESKTOP_VERSION}-mac-arm64.zip",
        f"OpenSquilla-{CURRENT_DESKTOP_VERSION}-win-x64.exe",
        f"opensquilla-{CURRENT_VERSION}-py3-none-any.whl",
        "SHA256SUMS",
        "latest-mac.yml",
        "latest.yml",
    ):
        assert name in notes
    assert notes.index("## ✨ What's Improved") < notes.index("## Downloads")
    assert "no manual data transfer is required" in normalized
    assert "Supported database migrations run automatically" in normalized
    assert f"No Windows Portable assets are published for {CURRENT_VERSION}" in notes
    assert f"{CURRENT_VERSION} Portable zip" in notes
    assert "## Upgrading from 0.5.8" in notes
    assert "Upgrading from 0.5.7 or earlier" in notes
    assert "Upgrading from 0.5.5 or earlier" in notes
    assert "must not\n> uninstall that build first" in notes
    assert r"%APPDATA%\OpenSquilla" in notes
    assert f"ghcr.io/tokenrhythm/opensquilla:{CURRENT_TAG}" in notes
    assert "`latest` tag follows the most recently verified release tag" in notes
    assert (
        "Goal Token budgets and foreground/background execution settings are retired" in normalized
    )
    assert "Ordinary channel authoring is unavailable on Windows" in normalized
    assert "Node.js 22.12+" in notes
    assert "legacy_v4_phase3" in notes
    assert "lightgbm_model_dir" in notes
    for asset in ("OpenSquilla-mac-arm64.dmg", "OpenSquilla-win-x64.exe"):
        assert (
            "https://opensquilla-releases.oss-cn-beijing.aliyuncs.com/releases/latest/"
            + asset
        ) in notes
    for doc in ("PRIVACY.md", "THIRD_PARTY_NOTICES.md", "CONTRIBUTORS.md"):
        assert f"https://github.com/TokenRhythm/opensquilla/blob/{CURRENT_TAG}/{doc}" in notes
    assert "releases/latest.html" not in notes
    assert "Synthetic fixtures" not in notes
    assert "release gate" not in notes
    assert "## Acknowledgements" in notes


def test_docs_index_links_current_release_notes() -> None:
    index = Path("docs/README.md").read_text(encoding="utf-8")

    assert f"releases/{CURRENT_VERSION}.md" in index
    assert "releases/0.4.0.md" in index


def test_historical_contributor_ledger_retains_055_attribution() -> None:
    ledger = Path("CONTRIBUTORS.md").read_text(encoding="utf-8")
    notes = Path("docs/releases/0.5.5.md").read_text(encoding="utf-8")
    section = ledger.split("## OpenSquilla 0.5.5", 1)[1].split("## OpenSquilla 0.5.4", 1)[0]

    expected = {
        "@Elioooon": "#1540",
        "@GuddXzy": "#1562",
        "@Kiuyor": "#1022",
        "@Kuang-xianxin": "#1752",
        "@LHMQ878": "#1056",
        "@Liu-RK": "#1671",
        "@LiuXinchen1997": "#1709",
        "@QinLuza": "#1137",
        "@Ramnath0521": "#1600",
        "@RickyYii": "#1422",
        "@ShaunMX": "#1532",
        "@YIKUAIBANZI": "#1715",
        "@freeaccount-create": "#1411",
        "@kingxiao630": "#1682",
        "@lifelmy": "#1684",
        "@lihongguang-0014": "#1754",
        "@lihongguang0014": "#1506",
        "@mengchao99": "#953",
        "@mikemikimike": "#1598",
        "@openvictory": "#1459",
        "@ptterjgf": "#1692",
        "@qiaoye2024": "#793",
        "@superbigcup325": "#1720",
        "@wanglei1346": "#1585",
        "@xiaohuzai": "#1570",
    }
    for login, evidence in expected.items():
        assert login in section
        assert login in notes
        assert evidence in section
    assert "Codex" not in section
    assert "Claude Code" not in section


def test_historical_056_release_records_browser_beta_and_contributors() -> None:
    notes = Path("docs/releases/0.5.6.md").read_text(encoding="utf-8")
    ledger = Path("CONTRIBUTORS.md").read_text(encoding="utf-8")
    section = ledger.split("## OpenSquilla 0.5.6", 1)[1].split(
        "## OpenSquilla 0.5.5",
        1,
    )[0]
    assert "Browser Use (Beta)" in notes
    assert "Desktop" in notes
    assert "not a replacement for your system browser" in " ".join(notes.split())
    for login, evidence in {
        "@angri450": "#1830",
        "@lihongguang-0014": "#1823",
        "@openvictory": "#1855",
    }.items():
        assert login in section
        assert login in notes
        assert evidence in section
